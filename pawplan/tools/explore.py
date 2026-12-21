"""Browse catalog for the Explore UI (categories + districts + listings)."""

from __future__ import annotations

from typing import Any

from pawplan.ingestion.geocode import DISTRICT_CENTROIDS
from pawplan.normalize import CANONICAL_DISTRICTS, normalize_district

DISTRICT_LABELS: dict[str, str] = {
    "Central/Western": "中西區",
    "Wan Chai": "灣仔區",
    "Eastern": "東區",
    "Southern": "南區",
    "Yau Tsim Mong": "油尖旺區",
    "Mong Kok": "旺角",
    "Sham Shui Po": "深水埗區",
    "Kowloon City": "九龍城區",
    "Wong Tai Sin": "黃大仙區",
    "Kwun Tong": "觀塘區",
    "Kwai Tsing": "葵青區",
    "Tsuen Wan": "荃灣區",
    "Tuen Mun": "屯門區",
    "Yuen Long": "元朗區",
    "North": "北區",
    "Tai Po": "大埔區",
    "Sha Tin": "沙田區",
    "Sai Kung": "西貢區",
    "Islands": "離島區",
}

CATEGORIES: list[dict[str, Any]] = [
    {
        "id": "restaurants",
        "label_en": "Restaurants",
        "label_zh": "寵物友善餐廳",
        "icon": "utensils",
        "blurb": "FEHD dog-permitted premises",
    },
    {
        "id": "parks",
        "label_en": "Pet Parks",
        "label_zh": "寵物公園",
        "icon": "trees",
        "blurb": "LCSD pet gardens & inclusive parks",
    },
    {
        "id": "malls",
        "label_en": "Malls",
        "label_zh": "寵物友善商場",
        "icon": "shopping-bag",
        "blurb": "Official policies + community listings",
    },
    {
        "id": "vets",
        "label_en": "Vets",
        "label_zh": "獸醫診所",
        "icon": "stethoscope",
        "blurb": "Clinics, dental & emergency",
    },
    {
        "id": "groomers",
        "label_en": "Grooming",
        "label_zh": "寵物美容",
        "icon": "scissors",
        "blurb": "Groomers across Hong Kong",
    },
]


def explore_catalog() -> dict[str, Any]:
    from collections import Counter
    from pawplan.database.locations import all_locations
    places = all_locations()
    counts = Counter(p['category'] for p in places)
    districts = Counter(p['district'] for p in places)
    ordered = list(CANONICAL_DISTRICTS)
    ordered += sorted(d for d in districts if d not in ordered)
    return {'total_venues': len(places),
            'categories': [{**cat, 'count': counts[cat['id']]} for cat in CATEGORIES],
            'districts': [{'id': d, 'label_en': d, 'label_zh': DISTRICT_LABELS.get(d, d),
                           'count': districts[d]} for d in ordered]}


def explore_browse(
    category: str,
    district: str | None = None,
    limit: int = 24,
    offset: int = 0,
) -> dict[str, Any]:
    from pawplan.database.locations import search_locations
    result = search_locations('', category, district, max(1, min(int(limit), 48)), max(0, int(offset)))
    return {**result, 'category': category, 'district': district, 'total': result['total_count'],
            'items': [{**p, 'tags': [p['place_type']]} for p in result['places']]}


def _jitter(place_id: str, lat: float, lon: float) -> tuple[float, float]:
    """Spread stacked district-centroid pins so they remain clickable."""
    import hashlib
    seed = int.from_bytes(hashlib.sha256(place_id.encode()).digest()[:4], "big") % 360
    # ~250–450 m at Hong Kong latitude
    dlat = 0.0035 * ((seed % 17) / 16.0 - 0.5)
    dlon = 0.0038 * (((seed // 17) % 17) / 16.0 - 0.5)
    return lat + dlat, lon + dlon


def explore_map_points(
    category: str = "all",
    district: str | None = None,
    limit: int = 400,
    q: str | None = None,
) -> dict[str, Any]:
    """Compact lat/lng payload for the Explore map (supports category=all)."""
    from pawplan.database.locations import search_locations
    limit = max(1, min(int(limit), 800))
    mixed = category in ('all', '*', '')
    result = search_locations(q or '', None if mixed else category, district, 10000 if mixed else limit)
    if mixed:
        # Keep every category discoverable when the restaurant directory is large.
        queues = [[p for p in result['places'] if p['category'] == c['id']] for c in CATEGORIES]
        selected = []
        while len(selected) < limit and any(queues):
            for queue in queues:
                if queue and len(selected) < limit:
                    selected.append(queue.pop(0))
        result['places'] = selected
        result['has_more'] = result['total_count'] > len(selected)
    points = [map_point(p) for p in result['places']]
    exact = sum(p['latitude'] is not None for p in points)
    return {**result, 'points': points, 'count': len(points), 'category': category,
            'district': district, 'q': q, 'geocoded': exact,
            'centroid_fallback': sum(p['precision'] == 'district_centroid' for p in points)}

def map_point(place, *, allow_district=True):
    """District placeholders belong to browsing only, never to a focused result."""
    from pawplan.database.landmarks import building_for
    point = dict(place, map_latitude=None, map_longitude=None, precision='missing')
    if place.get('latitude') is not None and place.get('longitude') is not None:
        point.update(map_latitude=place['latitude'], map_longitude=place['longitude'], precision='stored_location')
    elif building := building_for(place):
        point.update(map_latitude=building['latitude'], map_longitude=building['longitude'],
                     precision='building', building=building['name'], coordinate_source=building['source'])
    elif allow_district:
        centre = DISTRICT_CENTROIDS.get(normalize_district(place['district']) or place['district'])
        if centre:
            lat, lon = _jitter(place['place_id'], *centre)
            point.update(map_latitude=lat, map_longitude=lon, precision='district_centroid')
    return point


def focused_points(ids, center_id=None):
    """Resolve an ordered set, independent of browse filters, caps and ordering."""
    from pawplan.database.locations import all_locations, distance_km
    by_id = {alias: p for p in all_locations() for alias in p['source_ids']}
    found = {}
    missing = []
    center = None
    if center_id is not None:
        if center_id not in by_id:
            return {'error': 'place_not_found'}
        center = map_point(by_id[center_id], allow_district=False)
        if center['map_latitude'] is None:
            return {'error': 'missing_center_coordinates'}
        center['is_center'] = True
        found[center['place_id']] = center
    for rank, pid in enumerate(dict.fromkeys(ids), 1):
        if pid not in by_id:
            missing.append(pid)
            continue
        p = by_id[pid]
        if p['place_id'] in found:
            continue
        point = map_point(p, allow_district=False)
        if center:
            point['nearby_rank'] = rank
            if point['map_latitude'] is not None:
                point['distance_km'] = round(distance_km(
                    (center['map_latitude'], center['map_longitude']),
                    (point['map_latitude'], point['map_longitude'])), 3)
        found[p['place_id']] = point
    return {'points': list(found.values()), 'count': len(found), 'unresolved_ids': missing}


def chat_places(result):
    """Reuse displayed results only. Model citations have already been checked against tools."""
    from pawplan.tools.locations import LABELS
    rows = result.get('places')
    if rows is not None:
        points = [map_point(p, allow_district=False) for p in rows]
    else:
        ids = result.get('place_ids', [])
        if result['mode'] in {'dev', 'followup'}:
            ids = [pid for event in result['tool_trace'] for pid in event.get('place_ids', [])]
        points = focused_points(ids)['points'] if ids else []
    for p in points:
        if p.get('distance_label'):
            continue
        p['category_label'] = LABELS.get(p['category'], p['category'])
        reason = f"{p['district']} · {p['category_label']}"
        if p.get('distance_km') is not None:
            reason += f" · 直线约 {p['distance_km']:.2f} 公里"
        if p.get('building_distance_km') is not None:
            reason += f" · 建筑距沙田站约 {p['building_distance_km']:.2f} 公里"
        p['reason'] = reason
    return points
