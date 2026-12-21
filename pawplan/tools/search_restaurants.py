from pawplan.database.db import get_connection
from pawplan.ingestion.enrich_cuisine import is_second_source_url
from pawplan.normalize import cuisine_label_zh, marker_match_sql, normalize_cuisine, normalize_district
from pawplan.sources import apply_source_metadata, source_fields
from pawplan.tools.area_search import area_district_clause, nearest_locality_rows, search_area

MIN_CUISINE_CONFIDENCE = 0.7


def _area_filters(district: str, prefix: str = "") -> tuple[dict, str, dict]:
    area = search_area(district)
    districts = area.get("districts") or [normalize_district(district) or district]
    if not area.get("locality") and (normalize_district(district) or district) == "Mong Kok":
        districts = ["Mong Kok"]
    district_sql, params = area_district_clause(districts, prefix)
    clause = district_sql
    if area.get("markers"):
        marker_sql, marker_params = marker_match_sql(area["markers"], prefix)
        clause = f"{district_sql} AND {marker_sql}"
        params.update(marker_params)
    return area, clause, params


def _permission_count(conn, district: str) -> int:
    _area, clause, params = _area_filters(district)
    row = conn.execute(
        f"""
        SELECT COUNT(*) FROM restaurants
        WHERE {clause} AND dog_permission = 1
        """,
        params,
    ).fetchone()
    return int(row[0]) if row else 0


def search_restaurants(
    district: str,
    limit: int = 5,
    cuisine: str | None = None,
    **_ignored,
) -> dict:
    """Parameterized restaurant search. Never accepts raw SQL from the model.

    District + dog-permission is always required.
    Optional cuisine filter uses complementary second-source labels
    (OSM / human review) with confidence >= 0.7. FEHD has no official
    cuisine field. Heuristic name guesses are not cuisine_confirmed.
    Unmatched permission-only rows are never returned as cuisine hits.
    """
    limit = max(1, min(int(limit), 5))
    district_norm = normalize_district(district) or district
    area, area_clause, area_params = _area_filters(district)
    if area.get("locality"):
        district_norm = area["label"]
    cuisine_raw = (cuisine or "").strip() or None
    cuisine_code = normalize_cuisine(cuisine_raw) if cuisine_raw else None
    if cuisine_code == "unknown":
        cuisine_code = None if not cuisine_raw else cuisine_raw.replace(" ", "_")

    conn = get_connection()
    match_mode = "locality" if area.get("locality") else "district"
    total = 0
    match_ids: list[str] = []
    try:
        district_permission_count = _permission_count(conn, district)
        _area, cuisine_clause, cuisine_params = _area_filters(district, "r")
        if cuisine_code:
            cuisine_where = f"""
                FROM restaurants r
                INNER JOIN restaurant_cuisines c
                    ON c.restaurant_id = r.restaurant_id
                WHERE {cuisine_clause}
                  AND r.dog_permission = 1
                  AND c.cuisine_code = :cuisine
                  AND c.cuisine_confidence >= :min_conf
                  AND (
                    LOWER(c.cuisine_source_url) LIKE '%openstreetmap.org%'
                    OR LOWER(c.cuisine_source_url) LIKE '%gopaw.io%'
                    OR LOWER(c.cuisine_source_url) LIKE 'human_review://%'
                    OR LOWER(c.cuisine_source_url) LIKE 'human://pawplan%'
                  )
            """
            cuisine_bind = {
                **cuisine_params,
                "cuisine": cuisine_code,
                "min_conf": MIN_CUISINE_CONFIDENCE,
            }
            total = int(
                conn.execute(
                    f"SELECT COUNT(DISTINCT r.restaurant_id) {cuisine_where}",
                    cuisine_bind,
                ).fetchone()[0]
            )
            match_ids = [
                f"restaurant:{row[0]}"
                for row in conn.execute(
                    f"SELECT r.restaurant_id {cuisine_where} ORDER BY c.cuisine_confidence DESC, r.name_en ASC",
                    cuisine_bind,
                )
            ]
            rows = conn.execute(
                f"""
                SELECT r.restaurant_id, r.licence_no, r.name_en, r.name_zh, r.district, r.address,
                       r.latitude, r.longitude, r.opening_hours_json, r.source_url, r.last_verified_at,
                       c.cuisine_code, c.cuisine_label_zh, c.cuisine_label_en,
                       c.cuisine_source_url, c.cuisine_confidence
                {cuisine_where}
                ORDER BY c.cuisine_confidence DESC, r.name_en ASC
                LIMIT :limit
                """,
                {**cuisine_bind, "limit": limit},
            ).fetchall()
        else:
            total = district_permission_count
            match_ids = []
            rows = conn.execute(
                f"""
                SELECT r.restaurant_id, r.licence_no, r.name_en, r.name_zh, r.district, r.address,
                       r.latitude, r.longitude, r.opening_hours_json, r.source_url, r.last_verified_at
                FROM restaurants r
                WHERE {cuisine_clause}
                  AND r.dog_permission = 1
                ORDER BY r.name_en ASC
                LIMIT :limit
                """,
                {**cuisine_params, "limit": limit},
            ).fetchall()
        if area.get("locality") and not rows and not cuisine_code:
            parent_sql, parent_params = area_district_clause(area["districts"], "r")
            candidates = conn.execute(
                f"""
                SELECT r.restaurant_id, r.licence_no, r.name_en, r.name_zh, r.district, r.address,
                       r.latitude, r.longitude, r.opening_hours_json, r.source_url, r.last_verified_at
                FROM restaurants r
                WHERE {parent_sql}
                  AND r.dog_permission = 1
                """,
                parent_params,
            ).fetchall()
            nearby_rows = nearest_locality_rows(conn, area, candidates)
            total = len(nearby_rows)
            rows = nearby_rows[:limit]
            if rows:
                match_mode = "nearby"
        rows = apply_source_metadata(conn, "restaurant", rows)
    finally:
        conn.close()

    restaurants = []
    for row in rows:
        item = {
            "restaurant_id": row["restaurant_id"],
            "place_id": f"restaurant:{row['restaurant_id']}",
            "licence_no": row["licence_no"],
            "name_en": row["name_en"],
            "name_zh": row["name_zh"],
            "district": row["district"],
            "address": row["address"],
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "opening_hours_json": row["opening_hours_json"],
            "source_url": row["source_url"],
            "last_verified_at": row["last_verified_at"],
        }
        item.update(source_fields(row))
        if cuisine_code:
            item["cuisine_code"] = row["cuisine_code"]
            item["cuisine_label_zh"] = row["cuisine_label_zh"]
            item["cuisine_label_en"] = row["cuisine_label_en"]
            item["cuisine_source_url"] = row["cuisine_source_url"]
            item["cuisine_confidence"] = row["cuisine_confidence"]
        restaurants.append(item)

    query: dict = {"district": district_norm, "limit": limit}
    if cuisine_code:
        query["cuisine"] = cuisine_code

    confirmed = bool(cuisine_code) and bool(restaurants) and all(
        is_second_source_url(item.get("cuisine_source_url"))
        and float(item.get("cuisine_confidence") or 0) >= MIN_CUISINE_CONFIDENCE
        for item in restaurants
    )
    if cuisine_code:
        scope_note = (
            "Cuisine filter applied on complementary source labels (OSM / GoPaw / human "
            "review); FEHD has no official cuisine field. Heuristic name guesses "
            "are not confirmed. Unmatched dog-permitted venues are not returned as "
            f"{cuisine_label_zh(cuisine_code)} recommendations."
        )
    else:
        scope_note = (
            "Restaurant search is district + dog-permission. Pass cuisine to filter "
            "by complementary OSM/human-review labels; unmatched permission-only "
            "rows are not cuisine hits."
        )

    result = {
        "query": query,
        "count": len(restaurants),
        "total": total,
        "restaurants": restaurants,
        "scope_note": scope_note,
        "cuisine_filter_applied": bool(cuisine_code),
        "cuisine_confirmed": confirmed,
        "match_mode": match_mode,
        "district_permission_count": district_permission_count,
    }
    if cuisine_code:
        result["match_place_ids"] = match_ids
    return result
