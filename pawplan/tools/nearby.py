"""Search the shared catalog around one selected entity, independent of map filters."""
import re

from pawplan.database.landmarks import distance_reference
from pawplan.database.locations import category_name, get_location, search_locations
from pawplan.semantic import fold, semantic_intent
from pawplan.tools.explore import map_point

LABELS = {'parks': '宠物公园', 'community_park': 'GoPaw 公园（准入待核实）', 'pet_garden': '狗公园／宠物公园', 'inclusive_park': '宠物共享公园',
          'restaurants': '获准带狗食肆', 'vets': '兽医诊所', 'groomers': '宠物美容店', 'malls': '商场'}
AMENITIES = {'air_conditioned': '空调', 'vaccination': '疫苗接种', 'surgery': '手术', 'dental': '牙科',
             'checkup': '体检', 'imaging': '影像检查', 'separate_wards': '独立病房', 'icu': '深切治疗',
             'blood_bank': '血库', 'emergency': '急诊', '24hr_emergency': '24 小时急诊', 'outdoor_seating': '户外座位'}
FEATURE_PATTERNS = {'water': r'饮水|喝水|drinking fountain|water dispenser',
                    'latrine': r'狗厕|宠物厕|dog latrine', 'grass': r'草地|草坪|\b(?:grass|turf|lawn)\b'}


def facility_summary(place):
    info = place.get('facilities')
    if isinstance(info, dict):
        parts = [info.get(key + '_zh') or info.get(key + '_en') for key in ('facilities', 'ancillary')]
        if any(parts):
            return ' · '.join(dict.fromkeys(part for part in parts if part))
    if isinstance(info, list):
        services = [AMENITIES[item] for item in info if item in AMENITIES]
        if services:
            return '名录标注' + '、'.join(services) + '，请向店家确认'
    if place['category'] == 'restaurants':
        return '食环署名单列明可带狗，座位及体型限制请向分店确认'
    return '未收录具体设施，请向场地确认'


def find_nearby(center_id, category=None, radius_km=3, limit=8, query='', district=None, *, center=None, include_all=False):
    """Return distance-ranked recommendations plus the separate, stable map center."""
    center = center or get_location(center_id)
    empty = {'count': 0, 'places': []}
    if not center or center_id not in center['source_ids']:
        return {**empty, 'error': 'place_not_found'}
    origin = distance_reference(center)
    if not origin:
        return {**empty, 'error': 'missing_center_coordinates'}
    if not 0 < radius_km <= 100 or not 1 <= limit <= 80:
        return {**empty, 'error': 'invalid_radius_or_limit'}
    text = fold(query or '')
    inferred, features = semantic_intent(text) if text else (None, set())
    requested_category = fold(category or '')
    category = category_name(category) or inferred
    subtype = None
    if category == 'parks':
        features = features.union(k for k, pattern in FEATURE_PATTERNS.items() if re.search(pattern, text))
        if requested_category in {'inclusive_park', '宠物共享公园'} or re.search(r'共享公园|inclusive park', text):
            subtype = 'inclusive_park'
        elif requested_category in {'pet_garden', 'dog park', 'pet garden', '狗公园'} or re.search(r'狗公园|狗狗公园|狗只公园|专用公园|dog parks?|pet gardens?', text):
            subtype = 'pet_garden'
    else:
        features = set()
    args = dict(district=district, limit=None if include_all else limit, origin=(origin['latitude'], origin['longitude']),
                radius_km=radius_km, exclude_id=center['place_id'], required_features=features)
    result = search_locations('', category, park_type=subtype, **args)
    if result.get('error'):
        return result
    alternative = False
    if (subtype == 'pet_garden' and requested_category != 'pet_garden' and not result['count']
            and not re.search(r'只要|仅限|专用|不要共享|只找|only|off[- ]leash|放绳|脱绳', text)):
        shared = search_locations('', 'parks', park_type='inclusive_park', **args)
        if shared['count']:
            result = shared
            alternative = True
    context = dict(center_id=center['place_id'], center_name=center['name_zh'] or center['name_en'] or center['place_id'],
                   center_precision='stored_location' if origin is center else 'building',
                   center_building=origin.get('name') if origin is not center else None,
                   category=category, radius_km=radius_km, requested_type=subtype, alternative=alternative,
                   total_count=result['total_count'], distance_type='straight_line')
    places = []
    for row in result['places']:
        p = map_point(row)
        label = LABELS.get(p['place_type'], LABELS[p['category']])
        if p['distance_km'] == 0 and p['precision'] == 'building' and p['building'] == context['center_building']:
            distance = '同一建筑，铺位间距离未知'
        else:
            distance = f"直线约 {p['distance_km']:.2f} 公里" if p['distance_km'] >= 0.1 else (
                f"直线约 {round(p['distance_km'] * 1000)} 米" if p['distance_km'] else '参考点重合，实际距离未知')
        reason = f"{label} · {distance}"
        if p['place_type'] == 'inclusive_park':
            reason += ' · 须牵绳，注意指定范围'
        elif p['precision'] == 'building':
            reason += ' · 按建筑位置估算'
        p.update(category_label=label, distance_label=distance, facility_summary=facility_summary(p), reason=reason)
        places.append(p)
    return {**result, 'places': places, 'nearby': context, 'retrieval': 'sql+haversine'}
