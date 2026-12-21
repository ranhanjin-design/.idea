"""Resolve neighbourhood queries against parent-district records."""

from __future__ import annotations

import math
from typing import Any

from pawplan.normalize import marker_match_sql, resolve_search_area

NEARBY_RADII_KM = (3.0, 5.0)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    arc = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(arc))


def area_district_clause(districts: list[str], prefix: str = "") -> tuple[str, dict[str, str]]:
    column = f"{prefix}.district" if prefix else "district"
    params = {f"ad{index}": district for index, district in enumerate(districts)}
    placeholders = ", ".join(f":ad{index}" for index in range(len(districts)))
    return f"{column} IN ({placeholders})", params


def locality_anchor(conn, area: dict) -> tuple[float, float] | None:
    markers = area.get("markers") or []
    districts = area.get("districts") or []
    if not markers or not districts:
        return None
    marker_sql, marker_params = marker_match_sql(markers)
    district_sql, district_params = area_district_clause(districts)
    points: list[tuple[float, float]] = []
    for table in ("parks", "restaurants", "places"):
        rows = conn.execute(
            f"""
            SELECT latitude, longitude
            FROM {table}
            WHERE {district_sql}
              AND {marker_sql}
              AND latitude IS NOT NULL
              AND longitude IS NOT NULL
            """,
            {**district_params, **marker_params},
        ).fetchall()
        for row in rows:
            points.append((float(row["latitude"]), float(row["longitude"])))
    if not points:
        return None
    return (
        sum(point[0] for point in points) / len(points),
        sum(point[1] for point in points) / len(points),
    )


def rows_within_radius(
    rows: list[Any],
    anchor: tuple[float, float],
    radius_km: float,
) -> list[tuple[float, Any]]:
    hits = []
    for row in rows:
        lat, lon = row["latitude"], row["longitude"]
        if lat is None or lon is None:
            continue
        distance = haversine_km(anchor[0], anchor[1], float(lat), float(lon))
        if distance <= radius_km:
            hits.append((distance, row))
    hits.sort(key=lambda item: item[0])
    return hits


def nearest_locality_rows(conn, area: dict, rows: list[Any]) -> list[Any]:
    anchor = locality_anchor(conn, area)
    if anchor is None:
        return []
    for radius in NEARBY_RADII_KM:
        hits = rows_within_radius(rows, anchor, radius)
        if hits:
            return [row for _distance, row in hits]
    return []


def search_area(value: str | None) -> dict:
    return resolve_search_area(value)
