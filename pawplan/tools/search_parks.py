from pawplan.database.db import get_connection
from pawplan.normalize import marker_match_sql, normalize_district, park_districts_for_query
from pawplan.tools.area_search import nearest_locality_rows, search_area
from pawplan.tools.park_hours import is_open_at, parse_requested_minutes


def search_parks(
    district: str,
    park_type: str | None = None,
    require_dog_latrine: bool = False,
    limit: int = 5,
    open_at: str | int | None = None,
) -> dict:
    """Search LCSD pet gardens / inclusive parks. Parameterized only."""
    limit = max(1, min(int(limit), 5))
    district_norm = normalize_district(district) or district
    type_norm = None
    if park_type:
        raw = park_type.strip().lower().replace(" ", "_").replace("-", "_")
        aliases = {
            "pet_garden": "pet_garden",
            "dog_garden": "pet_garden",
            "petgarden": "pet_garden",
            "pet_park": "pet_garden",
            "dog_park": "pet_garden",
            "inclusive_park": "inclusive_park",
            "inclusive": "inclusive_park",
            "ipp": "inclusive_park",
            "宠物公园": "pet_garden",
            "寵物公園": "pet_garden",
            "狗公园": "pet_garden",
            "狗公園": "pet_garden",
            "宠物共享公园": "inclusive_park",
            "寵物共享公園": "inclusive_park",
            "共享公园": "inclusive_park",
        }
        type_norm = aliases.get(raw) or aliases.get(park_type) or raw

    open_minutes = None
    if isinstance(open_at, int):
        open_minutes = open_at
    elif isinstance(open_at, str) and open_at.strip():
        if open_at.strip().isdigit():
            open_minutes = int(open_at.strip())
        else:
            open_minutes = parse_requested_minutes(open_at)

    area = search_area(district)
    park_districts = park_districts_for_query(district) or park_districts_for_query(district_norm) or [district_norm]
    placeholders = ", ".join(f":d{i}" for i in range(len(park_districts)))
    clauses = [f"district IN ({placeholders})"]
    params: dict = {f"d{i}": value for i, value in enumerate(park_districts)}
    if area.get("markers"):
        marker_sql, marker_params = marker_match_sql(area["markers"])
        clauses.append(marker_sql)
        params.update(marker_params)
    if type_norm in {"pet_garden", "inclusive_park"}:
        clauses.append("park_type = :park_type")
        params["park_type"] = type_norm
    if require_dog_latrine:
        clauses.append("facilities_json LIKE :latrine")
        params["latrine"] = '%"has_dog_latrine": true%'

    sql = f"""
    SELECT park_id, park_type, name_en, name_zh, district, address,
           facilities_json, opening_hours, phone, latitude, longitude,
           source_url, last_verified_at
    FROM parks
    WHERE {' AND '.join(clauses)}
    ORDER BY
      CASE park_type WHEN 'pet_garden' THEN 0 ELSE 1 END,
      name_en ASC
    """

    conn = get_connection()
    match_mode = "district"
    try:
        rows = conn.execute(sql, params).fetchall()
        if area.get("locality"):
            match_mode = "locality"
            if not rows:
                nearby_clauses = [f"district IN ({placeholders})"]
                nearby_params = {f"d{i}": value for i, value in enumerate(park_districts)}
                if type_norm in {"pet_garden", "inclusive_park"}:
                    nearby_clauses.append("park_type = :park_type")
                    nearby_params["park_type"] = type_norm
                if require_dog_latrine:
                    nearby_clauses.append("facilities_json LIKE :latrine")
                    nearby_params["latrine"] = '%"has_dog_latrine": true%'
                candidates = conn.execute(
                    f"""
                    SELECT park_id, park_type, name_en, name_zh, district, address,
                           facilities_json, opening_hours, phone, latitude, longitude,
                           source_url, last_verified_at
                    FROM parks
                    WHERE {' AND '.join(nearby_clauses)}
                    """,
                    nearby_params,
                ).fetchall()
                rows = nearest_locality_rows(conn, area, candidates)
                if rows:
                    match_mode = "nearby"
    finally:
        conn.close()

    matched = []
    skipped_unparsed_hours = 0
    for row in rows:
        if open_minutes is not None:
            hours = row["opening_hours"]
            if not is_open_at(hours, open_minutes):
                if not hours:
                    skipped_unparsed_hours += 1
                continue
        matched.append(
            {
                "park_id": row["park_id"],
                "place_id": f"park:{row['park_id']}",
                "park_type": row["park_type"],
                "name_en": row["name_en"],
                "name_zh": row["name_zh"],
                "district": row["district"],
                "address": row["address"],
                "facilities_json": row["facilities_json"],
                "opening_hours": row["opening_hours"],
                "phone": row["phone"],
                "latitude": row["latitude"],
                "longitude": row["longitude"],
                "source_url": row["source_url"],
                "last_verified_at": row["last_verified_at"],
            }
        )
    parks = matched[:limit]

    return {
        "query": {
            "district": area.get("label") or district_norm,
            "park_type": type_norm,
            "require_dog_latrine": require_dog_latrine,
            "open_at": open_minutes,
            "limit": limit,
        },
        "count": len(parks),
        "total": len(matched),
        "parks": parks,
        "skipped_unparsed_hours": skipped_unparsed_hours,
        "match_mode": match_mode,
    }
