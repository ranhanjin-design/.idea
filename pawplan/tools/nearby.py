"""Nearby search around a selected place using straight-line distance."""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

from pawplan.database.db import get_connection
from pawplan.sources import compact
from pawplan.normalize import districts_compatible
from pawplan.tools.place_catalog import card_from_search_row, get_place, parse_json_field

CATEGORY_ALIASES = {
    "park": "parks",
    "parks": "parks",
    "pet_garden": "parks",
    "dog_park": "parks",
    "狗公园": "parks",
    "宠物公园": "parks",
    "restaurant": "restaurants",
    "restaurants": "restaurants",
    "餐厅": "restaurants",
    "食肆": "restaurants",
    "clinic": "vets",
    "vet": "vets",
    "vets": "vets",
    "诊所": "vets",
    "兽医": "vets",
    "groomer": "groomers",
    "groomers": "groomers",
    "美容": "groomers",
    "mall": "malls",
    "malls": "malls",
    "商场": "malls",
}

RADIUS_LADDER = (3.0, 5.0, 8.0)
DEDUP_METERS = 100.0


def normalize_nearby_category(category: str | None) -> str | None:
    if not category:
        return None
    raw = category.strip()
    return CATEGORY_ALIASES.get(raw) or CATEGORY_ALIASES.get(raw.lower()) or raw


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def _has_dog_latrine(card: dict) -> bool:
    facilities = parse_json_field(card.get("facilities_json"))
    return facilities.get("has_dog_latrine") in (True, "true", 1, "1")


def _normalize_phone(phone: str | None) -> str:
    digits = re.sub(r"\D+", "", phone or "")
    if digits.startswith("852") and len(digits) > 8:
        digits = digits[3:]
    return digits


def _normalize_name(card: dict) -> str:
    return compact(card.get("name_zh") or "") or compact(card.get("name_en") or "") or compact(card.get("name") or "")


def _authority_key(card: dict) -> tuple:
    source_url = (card.get("source_url") or "").lower()
    source_name = (card.get("source_name") or card.get("origin_source_name") or "").lower()
    afcd = 0 if ("afcd" in source_name or "pets.gov.hk" in source_url or "漁農" in source_name or "渔农" in source_name) else 1
    tier = card.get("evidence_tier")
    try:
        tier_n = int(tier)
    except (TypeError, ValueError):
        tier_n = 3
    return (tier_n, afcd, card.get("place_id") or "")


def _coords_close(left: dict, right: dict, max_km: float = DEDUP_METERS / 1000.0) -> bool:
    try:
        return (
            haversine_km(
                float(left["latitude"]),
                float(left["longitude"]),
                float(right["latitude"]),
                float(right["longitude"]),
            )
            <= max_km
        )
    except (TypeError, ValueError, KeyError):
        return False


_UNIT_TOKEN_RE = re.compile(
    r"(?:地下|地下層|地庫)?\s*([a-z]?\d+[a-z]?|\d*[a-z])\s*(?:號舖|号铺|號鋪|号鋪|舖|铺|鋪|shop|unit)",
    re.IGNORECASE,
)
_STREET_NO_RE = re.compile(r"(\d+(?:\s*[-–]\s*\d+)?)\s*號")
_EN_STREET_NO_RE = re.compile(
    r"\b(\d+(?:\s*[-–]\s*\d+)?)\s+(?:[a-z]+\s+){0,3}(?:street|st|road|rd|path|avenue|ave)\b",
    re.IGNORECASE,
)


def _address_markers(address: str | None) -> set[str]:
    text = unicodedata.normalize("NFKC", address or "").casefold()
    markers = set()
    for match in _UNIT_TOKEN_RE.finditer(text):
        token = re.sub(r"\s+", "", match.group(1).lower())
        if token:
            markers.add("unit:" + token)
    for match in _STREET_NO_RE.finditer(text):
        markers.add("no:" + re.sub(r"\s+", "", match.group(1)))
    for match in _EN_STREET_NO_RE.finditer(text):
        markers.add("no:" + re.sub(r"\s+", "", match.group(1)))
    return markers


def _addresses_conflict(left: dict, right: dict) -> bool:
    left_marks = _address_markers(left.get("address"))
    right_marks = _address_markers(right.get("address"))
    if not left_marks or not right_marks:
        return False
    left_units = {item for item in left_marks if item.startswith("unit:")}
    right_units = {item for item in right_marks if item.startswith("unit:")}
    if left_units and right_units and left_units != right_units:
        return True
    left_nos = {item for item in left_marks if item.startswith("no:")}
    right_nos = {item for item in right_marks if item.startswith("no:")}
    return bool(left_nos and right_nos and left_nos != right_nos)


def _same_place(left: dict, right: dict) -> bool:
    if not _coords_close(left, right):
        return False
    left_name = _normalize_name(left)
    right_name = _normalize_name(right)
    if not left_name or left_name != right_name:
        return False
    return not _addresses_conflict(left, right)


def dedupe_places(cards: list[dict]) -> list[dict]:
    """Merge duplicate nearby hits. Does not delete database rows."""
    clusters: list[list[dict]] = []
    for card in cards:
        placed = False
        for cluster in clusters:
            if any(_same_place(card, existing) for existing in cluster):
                cluster.append(card)
                placed = True
                break
        if not placed:
            clusters.append([card])

    merged = []
    for cluster in clusters:
        winner = sorted(cluster, key=_authority_key)[0]
        item = dict(winner)
        merged_ids = [row["place_id"] for row in cluster if row.get("place_id") != winner.get("place_id")]
        if merged_ids:
            item["merged_place_ids"] = merged_ids
        merged.append(item)
    return merged


def _candidate_rows(conn, category: str) -> list[dict]:
    if category == "parks":
        rows = conn.execute(
            """
            SELECT park_id, park_type, name_en, name_zh, district, address,
                   facilities_json, opening_hours, phone, latitude, longitude,
                   source_url, last_verified_at
            FROM parks
            WHERE latitude IS NOT NULL AND longitude IS NOT NULL
            """
        ).fetchall()
        return [card_from_search_row(dict(r), "parks") for r in rows]
    if category == "restaurants":
        rows = conn.execute(
            """
            SELECT restaurant_id, name_en, name_zh, district, address,
                   latitude, longitude, dog_permission, opening_hours_json,
                   source_url, last_verified_at
            FROM restaurants
            WHERE dog_permission = 1
              AND latitude IS NOT NULL AND longitude IS NOT NULL
            """
        ).fetchall()
        return [card_from_search_row(dict(r), "restaurants") for r in rows]
    type_map = {
        "malls": ("mall",),
        "vets": ("vet", "dental", "emergency"),
        "groomers": ("groomer",),
    }
    types = type_map.get(category)
    if not types:
        return []
    marks = ",".join("?" for _ in types)
    rows = conn.execute(
        f"""
        SELECT place_id, place_type, name_en, name_zh, district, address, phone,
               latitude, longitude, opening_hours_json, pet_policy_json,
               source_url, source_name, last_verified_at
        FROM places
        WHERE place_type IN ({marks})
          AND latitude IS NOT NULL AND longitude IS NOT NULL
        """,
        types,
    ).fetchall()
    return [card_from_search_row(dict(r), category) for r in rows]


def _filter_candidates(
    candidates: list[dict],
    *,
    origin_id: str,
    park_type: str | None,
    require_dog_latrine: bool,
) -> list[dict]:
    out = []
    for card in candidates:
        if card["place_id"] == origin_id:
            continue
        if park_type and card.get("place_type") != park_type:
            continue
        if require_dog_latrine and not _has_dog_latrine(card):
            continue
        out.append(card)
    return out


def _radius_steps(start_km: float) -> list[float]:
    start = round(float(start_km), 2)
    ladder = [step for step in RADIUS_LADDER if step + 1e-9 >= start]
    if any(abs(step - start) < 1e-9 for step in RADIUS_LADDER):
        return ladder or [min(start, 8.0)]
    return [start]


def _precise_hits(origin: dict, candidates: list[dict], radius_km: float) -> list[dict]:
    hits = []
    for card in candidates:
        if card.get("precision") != "geocoded":
            continue
        dist = haversine_km(
            float(origin["latitude"]),
            float(origin["longitude"]),
            float(card["latitude"]),
            float(card["longitude"]),
        )
        if dist <= radius_km:
            item = dict(card)
            item["distance_km"] = round(dist, 2)
            item["distance_note"] = "straight_line"
            hits.append(item)
    hits.sort(key=lambda row: (row["distance_km"], row.get("name") or ""))
    return hits


def _nearest_reliable(origin: dict, candidates: list[dict]) -> dict | None:
    nearest = None
    nearest_dist = None
    for card in candidates:
        if card.get("precision") != "geocoded":
            continue
        dist = haversine_km(
            float(origin["latitude"]),
            float(origin["longitude"]),
            float(card["latitude"]),
            float(card["longitude"]),
        )
        if nearest_dist is None or dist < nearest_dist:
            nearest_dist = dist
            nearest = dict(card)
            nearest["distance_km"] = round(dist, 2)
            nearest["distance_note"] = "straight_line"
    return nearest


def search_nearby(
    place_id: str,
    category: str,
    radius_km: float = 3.0,
    limit: int = 5,
    park_type: str | None = None,
    require_dog_latrine: bool = False,
) -> dict[str, Any]:
    origin = get_place(place_id)
    category_n = normalize_nearby_category(category)
    limit = max(1, min(int(limit), 100))
    radius_km = max(0.3, min(float(radius_km), 8.0))
    query = {
        "place_id": place_id,
        "category": category_n,
        "radius_km": radius_km,
        "limit": limit,
        "park_type": park_type,
        "require_dog_latrine": bool(require_dog_latrine),
    }
    if not origin:
        return {
            "query": query,
            "count": 0,
            "places": [],
            "error": "place_not_found",
        }
    query["place_id"] = origin["place_id"]
    if origin.get("latitude") is None or origin.get("longitude") is None:
        return {
            "query": query,
            "origin": origin,
            "count": 0,
            "places": [],
            "error": "missing_coordinates",
        }
    if category_n not in {"parks", "restaurants", "vets", "groomers", "malls"}:
        return {
            "query": query,
            "origin": origin,
            "count": 0,
            "places": [],
            "error": "unknown_category",
        }

    conn = get_connection()
    try:
        raw_candidates = _candidate_rows(conn, category_n)
    finally:
        conn.close()

    candidates = dedupe_places(
        _filter_candidates(
            raw_candidates,
            origin_id=origin["place_id"],
            park_type=park_type if category_n == "parks" else None,
            require_dog_latrine=bool(require_dog_latrine),
        )
    )

    origin_precise = origin.get("precision") == "geocoded"
    if not origin_precise:
        hits = []
        for card in candidates:
            if not districts_compatible(card.get("district"), origin.get("district")):
                continue
            item = dict(card)
            item["distance_km"] = None
            item["distance_note"] = "same_district_approximate"
            hits.append(item)
            hits.sort(key=lambda row: (row.get("name") or "", row.get("place_id") or ""))
        total = len(hits)
        hits = hits[:limit]
        return {
            "query": query,
            "origin": origin,
            "count": len(hits),
            "total": total,
            "places": hits,
            "distance_type": "same_district",
            "used_radius_km": None,
            "expanded_from_km": None,
            "inclusive_parks": [],
            "nearest_fallback": None,
            "note": "起点坐标是分区近似位置，结果按同一地区列出，不提供精确直线距离。",
        }

    steps = _radius_steps(radius_km)
    used_radius = steps[0]
    hits: list[dict] = []
    for step in steps:
        used_radius = step
        hits = _precise_hits(origin, candidates, step)
        if hits:
            break
    expanded_from = radius_km if used_radius > radius_km + 1e-9 else None
    total = len(hits)
    hits = hits[:limit]

    inclusive_parks: list[dict] = []
    inclusive_total = 0
    nearest_fallback = None
    want_inclusive = category_n == "parks" and park_type == "pet_garden" and (
        expanded_from is not None or not hits
    )
    if want_inclusive:
        inclusive_candidates = dedupe_places(
            _filter_candidates(
                raw_candidates,
                origin_id=origin["place_id"],
                park_type="inclusive_park",
                require_dog_latrine=bool(require_dog_latrine),
            )
        )
        inclusive_hits = _precise_hits(origin, inclusive_candidates, 3.0)
        inclusive_total = len(inclusive_hits)
        inclusive_parks = inclusive_hits[:limit]
    if category_n == "parks" and park_type == "pet_garden" and not hits:
        nearest_fallback = _nearest_reliable(origin, candidates)

    note = "距离为直线距离，不是步行或驾车路程。"
    if expanded_from is not None:
        note = (
            f"{expanded_from:g} 公里内没有找到结果，已放宽到 {used_radius:g} 公里。"
            "以下距离为直线距离，不是步行或驾车路程。"
        )
    return {
        "query": query,
        "origin": origin,
        "count": len(hits),
        "total": total,
        "places": hits,
        "distance_type": "straight_line",
        "used_radius_km": used_radius,
        "expanded_from_km": expanded_from,
        "inclusive_parks": inclusive_parks,
        "inclusive_total": inclusive_total,
        "nearest_fallback": nearest_fallback,
        "note": note,
    }


def attach_place_ids(rows: list[dict], category: str) -> list[dict]:
    return [card_from_search_row(row, category) for row in rows]
