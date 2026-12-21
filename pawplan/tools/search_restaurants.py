from pawplan.database.locations import identity_fields
from pawplan.tools.search_limits import MAX_RESULTS
from pawplan.database.db import get_connection
from pawplan.ingestion.enrich_cuisine import is_second_source_url
from pawplan.normalize import cuisine_label_zh, normalize_cuisine, normalize_district
from pawplan.sources import apply_source_metadata, source_fields

MIN_CUISINE_CONFIDENCE = 0.7


def _permission_count(conn, district: str) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) FROM restaurants
        WHERE district = :district AND dog_permission = 1
        """,
        {"district": district},
    ).fetchone()
    return int(row[0]) if row else 0


def search_restaurants(
    district: str,
    limit: int = MAX_RESULTS,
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
    limit = max(1, min(int(limit), MAX_RESULTS))
    district_norm = normalize_district(district) or district
    cuisine_raw = (cuisine or "").strip() or None
    cuisine_code = normalize_cuisine(cuisine_raw) if cuisine_raw else None
    if cuisine_code == "unknown":
        cuisine_code = None if not cuisine_raw else cuisine_raw.replace(" ", "_")

    conn = get_connection()
    try:
        district_permission_count = _permission_count(conn, district_norm)
        if cuisine_code:
            rows = conn.execute(
                """
                SELECT r.restaurant_id, r.licence_no, r.name_en, r.name_zh, r.district, r.address,
                       r.opening_hours_json, r.source_url, r.last_verified_at,
                       c.cuisine_code, c.cuisine_label_zh, c.cuisine_label_en,
                       c.cuisine_source_url, c.cuisine_confidence
                FROM restaurants r
                INNER JOIN restaurant_cuisines c
                    ON c.restaurant_id = r.restaurant_id
                WHERE r.district = :district
                  AND r.dog_permission = 1
                  AND c.cuisine_code = :cuisine
                  AND c.cuisine_confidence >= :min_conf
                  AND (
                    LOWER(c.cuisine_source_url) LIKE '%openstreetmap.org%'
                    OR LOWER(c.cuisine_source_url) LIKE 'human_review://%'
                    OR LOWER(c.cuisine_source_url) LIKE 'human://pawplan%'
                  )
                ORDER BY c.cuisine_confidence DESC, r.name_en ASC, r.restaurant_id ASC
                """,
                {
                    "district": district_norm,
                    "cuisine": cuisine_code,
                    "min_conf": MIN_CUISINE_CONFIDENCE,
                },
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT r.restaurant_id, r.licence_no, r.name_en, r.name_zh, r.district, r.address,
                       r.opening_hours_json, r.source_url, r.last_verified_at
                FROM restaurants r
                WHERE r.district = :district
                  AND r.dog_permission = 1
                ORDER BY r.name_en ASC, r.restaurant_id ASC
                """,
                {"district": district_norm},
            ).fetchall()
        total = len(rows)
        rows = apply_source_metadata(conn, "restaurant", rows[:limit])
    finally:
        conn.close()

    restaurants = []
    for row in rows:
        item = {
            "restaurant_id": row["restaurant_id"],
            "licence_no": row["licence_no"],
            "name_en": row["name_en"],
            "name_zh": row["name_zh"],
            "district": row["district"],
            "address": row["address"],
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

    restaurants = identity_fields(restaurants, "restaurant")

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
            "Cuisine filter applied on complementary source labels (OSM / human "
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
        "total_count": total,
        "has_more": total > len(restaurants),
        "count": len(restaurants),
        "restaurants": restaurants,
        "scope_note": scope_note,
        "cuisine_filter_applied": bool(cuisine_code),
        "cuisine_confirmed": confirmed,
    }
    if cuisine_code:
        result["district_permission_count"] = district_permission_count
    return result
