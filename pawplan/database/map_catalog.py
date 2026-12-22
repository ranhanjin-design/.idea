"""Identity-bound map points and alternate IDs from reviewed directory matches."""
from collections import defaultdict
import json

from pawplan.sources import source_identity

SCHEMA = """
CREATE TABLE IF NOT EXISTS map_coordinates (
    place_id TEXT PRIMARY KEY,
    identity_key TEXT NOT NULL,
    latitude REAL NOT NULL CHECK(latitude BETWEEN 22.1 AND 22.6),
    longitude REAL NOT NULL CHECK(longitude BETWEEN 113.8 AND 114.5),
    precision TEXT NOT NULL CHECK(precision IN ('building','stored_location')),
    label TEXT NOT NULL,
    source_url TEXT NOT NULL,
    reviewed_at TEXT NOT NULL,
    CHECK(latitude != 22.28 OR longitude != 114.16)
);
CREATE TABLE IF NOT EXISTS map_sources (
    source_id TEXT PRIMARY KEY,
    source_name TEXT NOT NULL,
    category TEXT NOT NULL,
    place_id TEXT,
    identity_key TEXT,
    source_identity TEXT,
    decision TEXT NOT NULL,
    source_url TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    reviewed_at TEXT NOT NULL,
    CHECK((place_id IS NULL) = (identity_key IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_map_sources_target ON map_sources(place_id);
"""


def load_catalog(conn):
    # Older installations are usable before their next database initialization.
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='map_sources'").fetchone():
        return {}, {}, {}
    points = {r['place_id']: dict(r) for r in conn.execute('SELECT * FROM map_coordinates')}
    links = defaultdict(list)
    blocked = {}
    for row in conn.execute('SELECT * FROM map_sources'):
        if not row['place_id']:
            blocked[row['source_id']] = row['source_identity']
            continue
        if row['source_id'] != row['place_id']:
            links[row['place_id']].append(row)
    return points, links, blocked


def apply_catalog(rows, catalog):
    """Resolve both ends before merging. Changed branches never inherit a link."""
    points, links, blocked = catalog
    if not (points or links or blocked):
        return rows
    identities = {r['place_id']: source_identity(r) for r in rows}
    hidden = {pid for pid, identity in blocked.items() if identity and identities.get(pid) == identity}
    for r in rows:
        pid = r['place_id']
        identity = identities[pid]
        point = points.get(pid)
        if point and identity != point['identity_key']:
            # A source re-import may retain its old coordinate columns after a move.
            if (r['latitude'], r['longitude']) == (point['latitude'], point['longitude']):
                r.update(latitude=None, longitude=None, coordinate_quality='stale_coordinates')
        if point and identity == point['identity_key']:
            r['coordinate_source'] = point['source_url']
            if point['precision'] == 'building':
                if r.get('origin_district'):
                    r['coordinate_quality'] = 'suspect_coordinates'
                r.update(latitude=None, longitude=None, map_building={
                    'identity_key': identity, 'name': point['label'], 'source': point['source_url'],
                    'latitude': point['latitude'], 'longitude': point['longitude']})
            else:
                r.update(latitude=point['latitude'], longitude=point['longitude'],
                         coordinate_quality='stored_location')
        for link in links.get(pid, ()):
            alias = link['source_id']
            if link['identity_key'] != identity:
                continue
            if alias in identities and identities[alias] != link['source_identity']:
                continue
            hidden.add(alias)
            r['source_ids'].append(alias)
            payload = json.loads(link['payload_json'])
            for name in (payload.get('name_en'), payload.get('name_zh')):
                if name and name not in r['aliases']:
                    r['aliases'].append(name)
    return [r for r in rows if r['place_id'] not in hidden]
