"""Unified place catalog shared by Agent, Map and navigation."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from functools import lru_cache
from typing import Any

from pawplan.database.db import get_connection, get_db_path
from pawplan.ingestion.geocode import DISTRICT_CENTROIDS, HK_BBOX, is_district_centroid, stable_jitter
from pawplan.normalize import normalize_district
from pawplan.sources import apply_source_metadata, source_fields

RESTAURANT_PREFIX = "restaurant:"
PARK_PREFIX = "park:"


def canonical_place_id(kind: str, raw_id: str) -> str:
    raw = (raw_id or "").strip()
    if not raw:
        return raw
    if raw.startswith((RESTAURANT_PREFIX, PARK_PREFIX)):
        return raw
    if kind == "restaurant":
        return f"{RESTAURANT_PREFIX}{raw}"
    if kind == "park":
        return f"{PARK_PREFIX}{raw}"
    return raw


def split_place_id(place_id: str) -> tuple[str, str]:
    raw = (place_id or "").strip()
    if raw.startswith(RESTAURANT_PREFIX):
        return "restaurant", raw[len(RESTAURANT_PREFIX) :]
    if raw.startswith(PARK_PREFIX):
        return "park", raw[len(PARK_PREFIX) :]
    return "place", raw


WEBSITE_TITLE_MARKERS = (
    "petcircle hk",
    "寵物美容店大全",
    "宠物美容店大全",
    "香港寵物美容店大全",
    "香港宠物美容店大全",
)
COMPATIBLE_DISTRICTS = (
    frozenset({"Mong Kok", "Yau Tsim Mong"}),
)
COMPACT_DISTRICT_KM = {
    "Central/Western": 12.0,
    "Wan Chai": 12.0,
    "Eastern": 12.0,
    "Southern": 14.0,
    "Yau Tsim Mong": 12.0,
    "Mong Kok": 12.0,
    "Sham Shui Po": 12.0,
    "Kowloon City": 12.0,
    "Wong Tai Sin": 12.0,
    "Kwun Tong": 12.0,
    "Kwai Tsing": 14.0,
    "Tsuen Wan": 16.0,
    "Sha Tin": 18.0,
}
LARGE_DISTRICT_KM = {
    "Tuen Mun": 28.0,
    "Yuen Long": 32.0,
    "North": 28.0,
    "Tai Po": 28.0,
    "Sai Kung": 32.0,
    "Islands": 36.0,
}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def address_looks_unreliable(address: str | None) -> bool:
    text = (address or "").strip()
    if not text:
        return False
    lowered = text.casefold()
    if any(marker in lowered or marker in text for marker in WEBSITE_TITLE_MARKERS):
        return True
    if lowered.startswith(("http://", "https://", "www.")):
        return True
    if " — " in text and ("hk" in lowered or "大全" in text):
        return True
    return False


def _in_hong_kong(lat: float, lon: float) -> bool:
    south, north, west, east = HK_BBOX
    return south <= lat <= north and west <= lon <= east


def _districts_compatible(left: str | None, right: str | None) -> bool:
    a = normalize_district(left) or (left or "")
    b = normalize_district(right) or (right or "")
    if not a or not b or a == b:
        return True
    return frozenset({a, b}) in COMPATIBLE_DISTRICTS


@lru_cache(maxsize=4)
def _coord_reliability_index(db_path: str, mtime_ns: int) -> dict[tuple[float, float], tuple[tuple[str, str, str], ...]]:
    del mtime_ns
    conn = get_connection()
    groups: dict[tuple[float, float], list[tuple[str, str, str]]] = {}
    try:
        queries = (
            "SELECT 'restaurant:' || restaurant_id AS place_id, district, IFNULL(address, '') AS address, latitude, longitude FROM restaurants WHERE latitude IS NOT NULL AND longitude IS NOT NULL",
            "SELECT 'park:' || park_id AS place_id, district, IFNULL(address, '') AS address, latitude, longitude FROM parks WHERE latitude IS NOT NULL AND longitude IS NOT NULL",
            "SELECT place_id, district, IFNULL(address, '') AS address, latitude, longitude FROM places WHERE latitude IS NOT NULL AND longitude IS NOT NULL",
        )
        for sql in queries:
            try:
                rows = conn.execute(sql).fetchall()
            except Exception:
                continue
            for row in rows:
                key = (round(float(row["latitude"]), 6), round(float(row["longitude"]), 6))
                groups.setdefault(key, []).append(
                    (str(row["place_id"]), str(row["district"] or ""), str(row["address"] or ""))
                )
    finally:
        conn.close()
    return {key: tuple(items) for key, items in groups.items()}


def _shared_coord_flags(place_id: str, district: str | None, lat: float, lon: float) -> list[str]:
    path = get_db_path()
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    index = _coord_reliability_index(str(path), mtime_ns)
    mates = index.get((round(lat, 6), round(lon, 6)), ())
    districts = {normalize_district(item[1]) or item[1] for item in mates if item[1]}
    if len(districts) >= 3:
        return ["shared_coord_multiple_districts"]
    if len(districts) == 2:
        labels = list(districts)
        if _districts_compatible(labels[0], labels[1]):
            return []
        unreliable = any(address_looks_unreliable(item[2]) or not item[2].strip() for item in mates)
        if unreliable:
            return ["shared_coord_cross_district"]
    del place_id, district
    return []


def _park_name_stem(name: str | None) -> str:
    text = unicodedata.normalize("NFKC", name or "").casefold()
    text = re.sub(r"[\(（][^\)）]*[\)）]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _norm_address(address: str | None) -> str:
    text = unicodedata.normalize("NFKC", address or "").casefold()
    return re.sub(r"\s+", "", text)


@lru_cache(maxsize=4)
def _park_coord_index(db_path: str, mtime_ns: int) -> tuple[dict, ...]:
    del mtime_ns
    conn = get_connection()
    rows = []
    try:
        fetched = conn.execute(
            """
            SELECT park_id, park_type, name_zh, name_en, district, address, latitude, longitude
            FROM parks
            WHERE latitude IS NOT NULL AND longitude IS NOT NULL
            """
        ).fetchall()
    except Exception:
        fetched = []
    finally:
        conn.close()
    for row in fetched:
        item = dict(row)
        item["place_id"] = canonical_place_id("park", str(item["park_id"]))
        rows.append(item)
    del db_path
    return tuple(rows)


@lru_cache(maxsize=4)
def _locality_points(db_path: str, mtime_ns: int, token: str) -> tuple[tuple[str, float, float], ...]:
    del mtime_ns
    conn = get_connection()
    points: list[tuple[str, float, float]] = []
    queries = (
        "SELECT 'restaurant:' || restaurant_id AS place_id, name_zh, name_en, address, latitude, longitude FROM restaurants WHERE latitude IS NOT NULL AND longitude IS NOT NULL",
        "SELECT 'park:' || park_id AS place_id, name_zh, name_en, address, latitude, longitude FROM parks WHERE latitude IS NOT NULL AND longitude IS NOT NULL",
        "SELECT place_id, name_zh, name_en, address, latitude, longitude FROM places WHERE latitude IS NOT NULL AND longitude IS NOT NULL",
    )
    try:
        for sql in queries:
            try:
                fetched = conn.execute(sql).fetchall()
            except Exception:
                continue
            for row in fetched:
                blob = f"{row['name_zh'] or ''} {row['name_en'] or ''} {row['address'] or ''}".casefold()
                if token in blob:
                    points.append((str(row["place_id"]), float(row["latitude"]), float(row["longitude"])))
    finally:
        conn.close()
    del db_path
    return tuple(points)


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _park_cross_flags(place_id: str, district: str | None, lat: float, lon: float) -> list[str]:
    if not str(place_id).startswith(PARK_PREFIX):
        return []
    path = get_db_path()
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    parks = _park_coord_index(str(path), mtime_ns)
    current = next((row for row in parks if row["place_id"] == place_id), None)
    if not current:
        return []

    reasons: list[str] = []
    stem_zh = _park_name_stem(current.get("name_zh"))
    stem_en = _park_name_stem(current.get("name_en"))
    address = _norm_address(current.get("address"))
    own_key = normalize_district(district) or (district or "")
    own_centroid = DISTRICT_CENTROIDS.get(own_key)
    own_dist = (
        _haversine_km(lat, lon, own_centroid[0], own_centroid[1]) if own_centroid else None
    )

    for other in parks:
        if other["place_id"] == place_id:
            continue
        if (other.get("park_type") or "") == (current.get("park_type") or ""):
            continue
        other_stem_zh = _park_name_stem(other.get("name_zh"))
        other_stem_en = _park_name_stem(other.get("name_en"))
        same_name = bool(
            (stem_zh and len(stem_zh) >= 4 and stem_zh == other_stem_zh)
            or (stem_en and len(stem_en) >= 6 and stem_en == other_stem_en)
        )
        other_address = _norm_address(other.get("address"))
        same_address = bool(address and other_address and len(address) >= 6 and address == other_address)
        if not (same_name or same_address):
            continue
        gap = _haversine_km(lat, lon, float(other["latitude"]), float(other["longitude"]))
        if gap <= 1.5:
            continue
        other_key = normalize_district(other.get("district")) or (other.get("district") or "")
        other_centroid = DISTRICT_CENTROIDS.get(other_key)
        other_dist = (
            _haversine_km(float(other["latitude"]), float(other["longitude"]), other_centroid[0], other_centroid[1])
            if other_centroid
            else None
        )
        farther = own_dist is not None and other_dist is not None and own_dist > other_dist + 0.2
        closer_elsewhere = False
        if own_dist is not None:
            nearest_other = min(
                (
                    _haversine_km(lat, lon, centroid[0], centroid[1])
                    for key, centroid in DISTRICT_CENTROIDS.items()
                    if key != own_key
                ),
                default=own_dist,
            )
            closer_elsewhere = own_dist - nearest_other > 4.0
        if farther or closer_elsewhere:
            reasons.append("cross_category_coord_mismatch")
            break

    blob = f"{current.get('name_zh') or ''} {current.get('name_en') or ''} {current.get('address') or ''}".casefold()
    locality_rules = (
        ("東涌", 8.0, 4),
        ("tung chung", 8.0, 4),
        ("灣仔", 6.0, 3),
        ("wan chai", 6.0, 3),
    )
    name_blob = f"{current.get('name_zh') or ''} {current.get('name_en') or ''}".casefold()
    for token, limit_km, min_refs in locality_rules:
        haystack = blob if token in {"東涌", "tung chung"} else name_blob
        if token not in haystack:
            continue
        refs = [
            point
            for point in _locality_points(str(path), mtime_ns, token)
            if point[0] != place_id
        ]
        if len(refs) < min_refs:
            continue
        median_lat = _median([point[1] for point in refs])
        median_lon = _median([point[2] for point in refs])
        if _haversine_km(lat, lon, median_lat, median_lon) > limit_km:
            reasons.append("locality_coord_mismatch")
            break
    return reasons


def assess_coord_reliability(
    *,
    place_id: str,
    district: str | None,
    address: str | None,
    lat: Any,
    lon: Any,
) -> tuple[str, list[str]]:
    if lat is None or lon is None:
        return "missing", ["missing_coordinates"]
    try:
        flat, flon = float(lat), float(lon)
    except (TypeError, ValueError):
        return "missing", ["invalid_coordinates"]
    if is_district_centroid(district, flat, flon):
        return "district_centroid", ["district_centroid"]

    reasons: list[str] = []
    if address_looks_unreliable(address):
        reasons.append("address_is_website_title")
    if not _in_hong_kong(flat, flon):
        reasons.append("outside_hong_kong")
    reasons.extend(_shared_coord_flags(place_id, district, flat, flon))
    reasons.extend(_park_cross_flags(place_id, district, flat, flon))

    key = normalize_district(district) or (district or "")
    centroid = DISTRICT_CENTROIDS.get(key)
    limit = COMPACT_DISTRICT_KM.get(key) or LARGE_DISTRICT_KM.get(key)
    if centroid and limit is not None:
        distance = _haversine_km(flat, flon, centroid[0], centroid[1])
        if distance > limit:
            reasons.append("far_from_assigned_district")

    # Keep unique reasons in encounter order.
    ordered = list(dict.fromkeys(reasons))
    if ordered:
        return "suspicious", ordered
    return "geocoded", []


def _coord_precision(district: str | None, lat: Any, lon: Any) -> str:
    precision, _reasons = assess_coord_reliability(
        place_id="",
        district=district,
        address=None,
        lat=lat,
        lon=lon,
    )
    return precision


def _display_name(row: dict) -> str:
    return row.get("name_zh") or row.get("name_en") or row.get("place_id") or ""


def _as_card(row: dict) -> dict:
    lat = row.get("latitude")
    lon = row.get("longitude")
    card = {
        "place_id": row["place_id"],
        "legacy_id": row.get("legacy_id") or row["place_id"],
        "category": row.get("category"),
        "place_type": row.get("place_type"),
        "name_en": row.get("name_en"),
        "name_zh": row.get("name_zh"),
        "name": _display_name(row),
        "district": row.get("district"),
        "address": row.get("address"),
        "latitude": lat,
        "longitude": lon,
        "precision": "missing",
        "coord_flags": [],
    }
    precision, flags = assess_coord_reliability(
        place_id=str(row.get("place_id") or ""),
        district=row.get("district"),
        address=row.get("address"),
        lat=lat,
        lon=lon,
    )
    card["precision"] = precision
    card["coord_flags"] = flags
    if precision == "suspicious":
        card["coord_note"] = "坐标待核实"
    if card["precision"] == "district_centroid":
        seed = str(row.get("legacy_id") or row.get("place_id") or "")
        card["latitude"], card["longitude"] = stable_jitter(seed, float(lat), float(lon))
    card.update({
        "opening_hours": row.get("opening_hours") or row.get("opening_hours_json"),
        "facilities_json": row.get("facilities_json"),
        "pet_policy_json": row.get("pet_policy_json"),
        "phone": row.get("phone"),
        "website": row.get("website"),
        "source_url": row.get("source_url"),
        "last_verified_at": row.get("last_verified_at"),
        "dog_permission": row.get("dog_permission"),
    })
    card.update(source_fields(row))
    return card


def _restaurant_row(conn, restaurant_id: str) -> dict | None:
    row = conn.execute(
        """
        SELECT restaurant_id, licence_no, name_en, name_zh, district, address,
               latitude, longitude, dog_permission, opening_hours_json,
               source_url, last_verified_at
        FROM restaurants
        WHERE restaurant_id = ?
        """,
        (restaurant_id,),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item = apply_source_metadata(conn, "restaurant", [item])[0]
    item["place_id"] = canonical_place_id("restaurant", restaurant_id)
    item["legacy_id"] = restaurant_id
    item["category"] = "restaurants"
    item["place_type"] = "restaurant"
    return item


def _park_row(conn, park_id: str) -> dict | None:
    row = conn.execute(
        """
        SELECT park_id, park_type, name_en, name_zh, district, address,
               facilities_json, opening_hours, phone, latitude, longitude,
               source_url, last_verified_at
        FROM parks
        WHERE park_id = ?
        """,
        (park_id,),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["place_id"] = canonical_place_id("park", park_id)
    item["legacy_id"] = park_id
    item["category"] = "parks"
    item["place_type"] = item.get("park_type") or "park"
    return item


def _venue_row(conn, place_id: str) -> dict | None:
    row = conn.execute(
        """
        SELECT place_id, place_type, name_en, name_zh, district, address,
               phone, website, latitude, longitude, opening_hours_json,
               amenities_json, pet_policy_json, source_url, source_name,
               last_verified_at
        FROM places
        WHERE place_id = ?
        """,
        (place_id,),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item = apply_source_metadata(conn, "place", [item])[0]
    item["legacy_id"] = place_id
    ptype = item.get("place_type") or ""
    if ptype == "mall":
        item["category"] = "malls"
    elif ptype in {"vet", "dental", "emergency"}:
        item["category"] = "vets"
    elif ptype == "groomer":
        item["category"] = "groomers"
    else:
        item["category"] = "places"
    return item


def get_place(place_id: str) -> dict | None:
    """Resolve a canonical or legacy place id to one shared record."""
    raw = (place_id or "").strip()
    if not raw:
        return None
    kind, local_id = split_place_id(raw)
    conn = get_connection()
    try:
        item = None
        if kind == "restaurant":
            item = _restaurant_row(conn, local_id)
        elif kind == "park":
            item = _park_row(conn, local_id)
        else:
            item = _venue_row(conn, local_id)
            if item is None:
                item = _restaurant_row(conn, local_id)
            if item is None:
                item = _park_row(conn, local_id)
        return _as_card(item) if item else None
    finally:
        conn.close()


def get_places(place_ids: list[str]) -> list[dict]:
    cards = []
    seen = set()
    for place_id in place_ids:
        card = get_place(place_id)
        if not card or card["place_id"] in seen:
            continue
        seen.add(card["place_id"])
        cards.append(card)
    return cards


def card_from_search_row(row: dict, category: str) -> dict:
    item = dict(row)
    if category == "restaurants":
        legacy = item.get("restaurant_id") or item.get("legacy_id") or item.get("id")
        item["place_id"] = item.get("place_id") or canonical_place_id("restaurant", str(legacy))
        item["legacy_id"] = legacy
        item["category"] = "restaurants"
        item["place_type"] = "restaurant"
    elif category == "parks":
        legacy = item.get("park_id") or item.get("legacy_id") or item.get("id")
        item["place_id"] = item.get("place_id") or canonical_place_id("park", str(legacy))
        item["legacy_id"] = legacy
        item["category"] = "parks"
        item["place_type"] = item.get("park_type") or item.get("place_type") or "park"
    else:
        legacy = item.get("place_id") or item.get("legacy_id") or item.get("id")
        item["place_id"] = str(legacy)
        item["legacy_id"] = legacy
        ptype = item.get("place_type") or ""
        if ptype == "mall":
            item["category"] = "malls"
        elif ptype in {"vet", "dental", "emergency", "clinic"}:
            item["category"] = "vets"
        elif ptype == "groomer":
            item["category"] = "groomers"
        else:
            item["category"] = item.get("category") or "places"
    return _as_card(item)


def parse_json_field(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        data = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}
