"""Shared, read-through location registry. No second copy of venue data.

Existing source IDs are retained. Exact same-name/address records can share an
identity; different addresses never merge. Missing coordinates stay missing.
"""
from __future__ import annotations

import json
import math
import sqlite3
import re
from pathlib import Path

from pawplan.semantic import fold, semantic_intent, park_features, semantic_ranker
from pawplan.database.db import get_connection
from pawplan.database.map_catalog import apply_catalog, load_catalog
from pawplan.database.landmarks import PARK_POINTS, SUSPECT_PARK_POINTS, distance_reference
from pawplan.normalize import normalize_district, detect_district_in_text
from pawplan.sources import apply_source_metadata, compact, place_source_order, source_fields, source_identity
from pawplan.ingestion.geocode import DISTRICT_CENTROIDS

# Reviewed exceptions for misclassified directory entries. Changes to a
# branch's name/address invalidate the correction, just like source metadata.
_CORRECTIONS = json.loads((Path(__file__).resolve().parents[2] /
                           'data/knowledge/district_corrections.json').read_text(encoding='utf-8'))

_PHONES = json.loads((Path(__file__).resolve().parents[2] /
                      'data/knowledge/phones.json').read_text(encoding='utf-8'))
_PARK_OFFICES = {'gopaw_park_442': {'identity': 'da3f5cc6cf661d8746bad9d2c7db399752b58d7f47c3512e324c51180def3841', 'phone': '2351 7525（管理处）'}, 'gopaw_park_954': {'identity': '1c9c1ba55ec2c7e753b418d924f4127d6bdd350b847afad0ec7a9f4c7e094565', 'phone': '2553 0742（管理处）'}}


def _attach_phone(place):
    if place.get('phone'):
        return
    pid = place['place_id']
    record = _PHONES['records'].get(pid) or _PARK_OFFICES.get(pid)
    if record and record['identity'] == source_identity(place):
        place['phone'] = record['phone']
        if pid in _PARK_OFFICES:
            place['phone_source_url'] = 'https://www.lcsd.gov.hk/clpss/tc/webApp/ContactAccessDetails.do?lsb=ALL&type=lsb&value=ALL'
        else:
            detail = 'https://www.pawsomeisland.com/zh-tw/pages/pet-dining-' + pid.replace('_', '-')
            place['branch_url'] = detail
            if place['phone']:
                place['phone_source_url'] = detail
                place['phone_checked'] = _PHONES['checked']
    else:
        place['phone'] = None


def phone_line(place):
    if not place.get('phone'):
        return '电话资料不足'
    link = place.get('phone_source_url')
    return '联系电话：' + place['phone'] + (f" · [电话来源]({link})" if link else '')


CATEGORIES = {'restaurant': 'restaurants', 'pet_garden': 'parks', 'inclusive_park': 'parks', 'community_park': 'parks',
              'mall': 'malls', 'vet': 'vets', 'dental': 'vets', 'emergency': 'vets', 'groomer': 'groomers'}
CATEGORY_ALIASES = {'餐厅': 'restaurants', '餐廳': 'restaurants', '公园': 'parks', '公園': 'parks',
                    '商场': 'malls', '商場': 'malls', 'clinic': 'vets', '诊所': 'vets',
                    '獸醫': 'vets', '兽医': 'vets', '美容': 'groomers', 'grooming': 'groomers', 'park': 'parks', 'dog park': 'parks', 'pet garden': 'parks',
                    '狗公园': 'parks', '宠物公园': 'parks', '宠物共享公园': 'parks',
                    '购物中心': 'malls', 'shopping mall': 'malls', '宠物美容': 'groomers',
                    '兽医诊所': 'vets', '宠物医院': 'vets', 'veterinary clinic': 'vets',
                    '食肆': 'restaurants', '宠物友善餐厅': 'restaurants'}


def category_name(value):
    if not value:
        return None
    value = value.strip().lower()
    value = fold(value)
    return CATEGORY_ALIASES.get(value, CATEGORIES.get(value, value))


def _json(value):
    try:
        return json.loads(value) if value else None
    except (ValueError, TypeError):
        return None


def coordinates(row):
    """Classify stored coordinates; non-null alone does not mean geocoded."""
    lat, lon = row.get('latitude'), row.get('longitude')
    try:
        lat, lon = float(lat), float(lon)
        if not (math.isfinite(lat) and math.isfinite(lon) and 22 <= lat <= 23 and 113.5 <= lon <= 115):
            raise ValueError
    except (TypeError, ValueError):
        return None, None, 'missing'
    centre = DISTRICT_CENTROIDS.get(normalize_district(row.get('district')) or row.get('district'))
    if centre and abs(lat-centre[0]) < 0.000001 and abs(lon-centre[1]) < 0.000001:
        return None, None, 'district_centroid'
    return lat, lon, 'stored_location'  # not an independent accuracy verification


def name_key(name):
    return compact(fold(name or ''))


def _source_rows(conn, table, category, district):
    clauses, params = [], []
    if district:
        params.append(district)
        if table == 'places':
            clauses.append('(district = ? OR place_id IN (SELECT key FROM json_each(?)))')
            params.append(json.dumps(_CORRECTIONS))
        else:
            clauses.append('district = ?')
    if table == 'restaurants':
        clauses.append('dog_permission = 1')
    if category and table == 'places':
        kinds = [kind for kind, group in CATEGORIES.items() if group == category]
        clauses.append('place_type IN (' + ','.join('?' for _ in kinds) + ')')
        params.extend(kinds)
    where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
    return conn.execute(f'SELECT * FROM {table}' + where, params).fetchall()


def all_locations(category=None, district=None):
    conn = get_connection()
    try:
        catalog = load_catalog(conn)
        reviewed_aliases = {}
        try:
            for alias in conn.execute('SELECT entity_type,source_id,alias,identity_key FROM location_aliases'):
                reviewed_aliases.setdefault((alias[0], alias[1], alias[3]), []).append(alias[2])
        except sqlite3.OperationalError as exc:
            if 'no such table' not in str(exc):
                raise
        rows = []
        for table, key, entity in [('restaurants', 'restaurant_id', 'restaurant'), ('parks', 'park_id', 'park'), ('places', 'place_id', 'place')]:
            if category and table != (category if category in ('restaurants', 'parks') else 'places'):
                continue
            # Resolve directory aliases before district filtering, including
            # records with a wrong district in the original directory.
            scope = None if table == 'places' and catalog[1] else district
            raw = _source_rows(conn, table, category, scope)
            if entity != 'park':
                raw = apply_source_metadata(conn, entity, raw)
            for record in raw:
                r = dict(record)
                if entity == 'restaurant' and not r.get('dog_permission'):
                    continue
                if r.get('source_status') == 'unverified':
                    continue
                kind = 'restaurant' if entity == 'restaurant' else r.get('park_type') or r.get('place_type')
                if kind == 'community_park':
                    r.update(source_name='GoPaw', evidence_tier=3, source_scope='directory_listing',
                             source_note='GoPaw 社区收录，宠物准入及活动范围待核实。')
                identity = source_identity(r)
                correction = _CORRECTIONS.get(r[key])
                if correction and correction['identity'] == identity:
                    r['origin_district'] = r['district']
                    r['district'] = correction['district']
                if scope and r['district'] != scope:
                    continue
                lat, lon, quality = coordinates(r)
                if entity == 'park':
                    if SUSPECT_PARK_POINTS.get(r[key]) == (lat, lon):
                        lat, lon, quality = None, None, 'suspect_coordinates'
                    reference = PARK_POINTS['points'].get(r[key])
                    if lat is None and reference and reference['identity'] == identity:
                        lat, lon, quality = coordinates({**r, **reference})
                        if lat is not None:
                            r['coordinate_source'] = PARK_POINTS['source']
                if r.get('origin_district') and (lat, lon) == (22.28, 114.16):
                    lat, lon, quality = None, None, 'suspect_coordinates'
                aliases = [r.get('name_en'), r.get('name_zh')]
                aliases.extend(reviewed_aliases.get((entity, r[key], identity), []))
                rows.append({**r, 'place_id': r[key], 'id': r[key], 'entity_type': entity,
                             'category': CATEGORIES.get(kind, kind), 'place_type': kind,
                             'aliases': list(dict.fromkeys(n for n in aliases if n and name_key(n) not in {'没有记录', 'norecordfound', 'na'})),
                             'latitude': lat, 'longitude': lon, 'coordinate_quality': quality,
                             'pet_rules': _json(r.get('pet_policy_json')) or ({'dog_permitted': True} if entity == 'restaurant' else None),
                             'facilities': _json(r.get('facilities_json') or r.get('amenities_json')),
                             'source_ids': [r[key]]})
    finally:
        conn.close()
    rows = apply_catalog(rows, catalog)
    if district:
        rows = [r for r in rows if r["district"] == district]
    # Safe exact entity resolution only. Do not merge branches by name/district.
    groups = []
    seen_ids = set()
    identity_index = {}
    for row in sorted(rows, key=lambda r: (r.get('evidence_tier', 1 if r['entity_type'] == 'park' else 3), r['place_id'])):
        if row['place_id'] in seen_ids:
            raise ValueError('Location ID collision across source tables: ' + row['place_id'])
        seen_ids.add(row['place_id'])
        names = sorted({name_key(n) for n in row['aliases'] if name_key(n)})
        # Preserve number separators: 1-2 and 12 may identify different shops.
        address = re.sub(r'[\s,，]+', '', fold(row.get('address') or ''))
        kind = row['category']
        if row['entity_type'] == 'park':
            kind = row['place_type']
        elif row['entity_type'] == 'restaurant':
            kind = ('restaurant', row.get('licence_no') or row['place_id'])
        keys = [(kind, row['district'], address, name) for name in names] if address else []
        candidates = {g['place_id']: g for key in keys for g in identity_index.get(key, [])}
        phone = compact(row.get('phone')).removeprefix('852')
        compatible = [g for g in candidates.values() if not phone or not g['_phones'] or phone in g['_phones']]
        # An alias shared by two conflicting records is not enough to pick one.
        if len(compatible) == 1:
            target = compatible[0]
            target['source_ids'].extend(row['source_ids'])
            target['aliases'] = list(dict.fromkeys(target['aliases'] + row['aliases']))
            target.setdefault('place_types', [target['place_type']])
            if row['place_type'] not in target['place_types']:
                target['place_types'].append(row['place_type'])
        else:
            target = row
            target['_phones'] = set()
            groups.append(target)
        if phone:
            target['_phones'].add(phone)
        for key in keys:
            bucket = identity_index.setdefault(key, [])
            if target not in bucket:
                bucket.append(target)
    for group in groups:
        del group['_phones']
        _attach_phone(group)
    return groups


def get_location(place_id):
    return next((r for r in all_locations() if place_id in r['source_ids']), None)


def distance_km(origin, point):
    lat1, lon1 = map(math.radians, origin)
    lat2, lon2 = map(math.radians, point)
    a = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 12742 * math.asin(min(1, math.sqrt(a)))


def search_locations(query='', category=None, district=None, limit=20, offset=0, bbox=None,
                     *, origin=None, radius_km=None, exclude_id=None, semantic=False, park_type=None, required_features=()):
    raw_category = fold(category or '').strip()
    category = category_name(category)
    subtype = {'dog park': 'pet_garden', '狗公园': 'pet_garden', 'pet garden': 'pet_garden',
               'pet_garden': 'pet_garden', 'inclusive_park': 'inclusive_park', 'community_park': 'community_park',
               '宠物共享公园': 'inclusive_park'}.get(raw_category)
    empty = {'count': 0, 'total_count': 0, 'places': [], 'has_more': False}
    if category and category not in set(CATEGORIES.values()):
        return {**empty, 'error': 'unknown_category'}
    if origin is not None or radius_km is not None:
        if (not origin or len(origin) != 2 or not -90 <= origin[0] <= 90 or not -180 <= origin[1] <= 180
                or radius_km is None or not 0 < radius_km <= 100):
            return {**empty, 'error': 'invalid_radius_or_origin'}
    district = normalize_district(district)
    inferred, features = semantic_intent(query) if semantic else (None, set())
    if inferred and category and inferred != category:
        return {**empty, 'error': 'category_conflict'}
    category = category or inferred
    features = features.union(required_features)
    if inferred:
        district = district or detect_district_in_text(fold(query))
        rank = semantic_ranker(query)
        if category == 'parks':
            if re.search(r'共享公园|inclusive park', fold(query)):
                subtype = 'inclusive_park'
            elif re.search(r'狗公园|dog park|pet garden|专用公园', fold(query)):
                subtype = 'pet_garden'
    subtype = park_type or subtype
    q = name_key(query)
    tokens = [name_key(t) for t in fold(query).split() if name_key(t)]
    matches = []
    missing = 0
    for r in all_locations(category, district):
        if subtype and r['place_type'] != subtype:
            continue
        if exclude_id in r['source_ids']:
            continue
        if features and not features.issubset(park_features(r)):
            continue
        if bbox or origin:
            reference = distance_reference(r)
            if not reference or reference['latitude'] is None:
                missing += 1
                continue
            if bbox:
                south, west, north, east = bbox
                if not (south <= reference['latitude'] <= north and west <= reference['longitude'] <= east):
                    continue
            if origin:
                distance = distance_km(origin, (reference['latitude'], reference['longitude']))
                if reference is not r:
                    r.update(building=reference['name'], coordinate_source=reference['source'],
                             map_latitude=reference['latitude'], map_longitude=reference['longitude'], precision='building')
                if distance > radius_km:
                    continue
                r['distance_km'] = round(distance, 3)
        score = 0
        if q:
            names = [name_key(n) for n in r['aliases']]
            haystack = ' '.join(names + [name_key(r.get('address')), name_key(r['district'])])
            if q in names or query.strip() in r['source_ids']:
                score = 3
            elif any(q in n for n in names):
                score = 2
            elif q in haystack or tokens and all(t in haystack for t in tokens):
                score = 1
            elif not inferred:
                continue
        if inferred:
            r['semantic_similarity'] = rank(r)
        matches.append((score, r))
    matches.sort(key=lambda pair: (pair[1].get('distance_km', 0), -pair[0],
                                   -pair[1].get('semantic_similarity', 0), place_source_order(pair[1]), pair[1]['place_id']))
    if inferred and any(score == 3 for score, _ in matches):
        matches = [(score, r) for score, r in matches if score == 3]
    total = len(matches)
    page = matches[offset:None if limit is None else offset + limit]
    return {'count': len(page), 'total_count': total,
            'places': [r for _, r in page], 'has_more': offset + len(page) < total,
            'missing_coordinates': missing, 'category': category, 'features': sorted(features),
            'retrieval': 'lsa+sql' if inferred else 'lexical+sql'}


def identity_fields(rows, entity):
    """Enrich legacy responses without changing their source-specific ID fields."""
    category = {'restaurant': 'restaurants', 'park': 'parks'}.get(entity)
    registry = {source_id: r for r in all_locations(category) for source_id in r['source_ids']}
    key = {'restaurant': 'restaurant_id', 'park': 'park_id', 'place': 'place_id'}[entity]
    result = []
    for row in rows:
        item = dict(row)
        location = registry.get(item[key])
        if location:
            if entity == "place":
                item.update(location)
            else:
                item.update(source_fields(location))
            for field in ('branch_url', 'phone', 'phone_source_url', 'phone_checked', 'place_id', 'latitude', 'longitude', 'coordinate_quality', 'coordinate_source', 'aliases', 'category'):
                if field in location:
                    item[field] = location[field]
        result.append(item)
    return result
