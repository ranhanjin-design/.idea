"""Reviewed HK Address Lookup Service building points. Never overwrite shop coordinates."""
import json
from pathlib import Path

from pawplan.sources import source_identity

LANDMARKS = json.loads((Path(__file__).resolve().parents[2] /
                        'data/knowledge/map_landmarks.json').read_text(encoding='utf-8'))
_BUILDINGS = {pid: building for building in LANDMARKS.values() for pid in building['identities']}


def building_for(place):
    if building := place.get('map_building'):
        return building if building['identity_key'] == source_identity(place) else None
    building = _BUILDINGS.get(place['place_id'])
    if building and building['identities'][place['place_id']] == source_identity(place):
        return building
    return None


# Known implausible source pairs (wrong district or shared by unrelated parks).
# An updated coordinate on re-import is not blacklisted by ID alone.
SUSPECT_PARK_POINTS = {
    'lcsd_pg_057': (22.50027777777778, 114.13055555555555),  # 屯門河(東岸)花園
    'lcsd_pg_058': (22.281944444444445, 114.13055555555555),  # 大埔海濱公園 (近大發街公園入口)
    'lcsd_pg_060': (22.281944444444445, 114.13055555555555),  # 啟德車站廣場
    'lcsd_pg_2Q8c8vWUzL': (22.5675, 114.36083333333333),  # 牛池灣公園
    'lcsd_pg_bTjyIt9i9z': (22.33833333333333, 114.2075),  # 灣仔臨時海濱花園
    'lcsd_pg_l0L3PTStTX': (22.56527777777778, 114.33666666666666),  # 東啟德公園
    'lcsd_pg_p1YzFFa3oO': (22.31222222222222, 114.17194444444445),  # 大窩口道遊樂場
}
_PARK_PATH = Path(__file__).resolve().parents[2] / 'data/knowledge/park_points.json'
PARK_POINTS = json.loads(_PARK_PATH.read_text(encoding='utf-8')) if _PARK_PATH.exists() else {'points': {}}


def distance_reference(place):
    """A shared geospatial origin/target. Never use browse-only district pins."""
    if place.get('latitude') is not None and place.get('longitude') is not None:
        return place
    return building_for(place)
