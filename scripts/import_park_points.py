"""Build an offline, identity-bound coordinate overlay from LCSD CSDI GeoJSON."""
import argparse
import json
from collections import defaultdict
from pathlib import Path

from pawplan.database.locations import all_locations, coordinates, name_key
from pawplan.ingestion.park_sources import DISTRICT_IDS, DISTRICT_LABELS
from pawplan.sources import source_identity

SOURCE = 'https://portal.csdi.gov.hk/server/services/common/lcsd_rcd_1670384557490_22821/MapServer/WFSServer?service=WFS&version=2.0.0&request=GetFeature&typeNames=csdi:IPPET&outputFormat=geojson&srsName=EPSG:4326'
OUTPUT = Path(__file__).resolve().parents[1] / 'data/knowledge/park_points.json'


def build(features, parks):
    def key(district, name, address):
        return name_key(district.removesuffix('區')), name_key(name), name_key(address)

    points = defaultdict(list)
    for feature in features:
        data = feature['properties']
        geometry = feature.get('geometry') or {}
        if geometry.get('type') != 'Point' or data.get('FacilityTypeTC') != '寵物共享公園':
            continue
        lon, lat = geometry['coordinates'][:2]
        points[key(data['DistrictTC'], data['NameTC'], data['AddressTC'])].append((lat, lon))
    matches = {}
    for p in parks:
        if p['place_type'] != 'inclusive_park' or not p['address'] or not p['name_zh']:
            continue
        district = DISTRICT_LABELS[DISTRICT_IDS[p['district']] - 1]
        candidates = points[key(district, p['name_zh'], p['address'])]
        if len(candidates) != 1:
            continue
        lat, lon = candidates[0]
        if coordinates(dict(p, latitude=lat, longitude=lon))[0] is None:
            continue
        matches[p['place_id']] = dict(latitude=lat, longitude=lon, identity=source_identity(p))
    return matches


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('geojson', type=Path, help=SOURCE)
    args = parser.parse_args()
    features = json.loads(args.geojson.read_text(encoding='utf-8'))['features']
    matches = build(features, all_locations('parks'))
    if not matches:
        raise ValueError('No exact matches, check the source schema')
    OUTPUT.write_text(json.dumps({'source': SOURCE, 'points': matches}, ensure_ascii=False, indent=2) + '\n')
    print(f'{len(matches)} unambiguous park coordinates')
