"""Check the reviewed SQLite map against an optional GoPaw API snapshot."""
import argparse
from collections import Counter
import json
from pathlib import Path

from pawplan.database.db import get_connection
from pawplan.database.locations import all_locations
from pawplan.tools.explore import map_point

CATEGORIES = {'park': 'parks', 'mall': 'malls', 'groomer': 'groomers'}


def audit(snapshot=None):
    conn = get_connection()
    try:
        sources = {r['source_id']: dict(r) for r in conn.execute(
            "SELECT * FROM map_sources WHERE source_name='GoPaw'")}
        points = {r['place_id']: dict(r) for r in conn.execute('SELECT * FROM map_coordinates')}
    finally:
        conn.close()
    places = [map_point(p) for p in all_locations()
              if p['category'] in CATEGORIES.values()]
    aliases = {sid: p for p in places for sid in p['source_ids']}
    report = dict(coverage={cat: dict(Counter(p['precision'] for p in places if p['category']==cat))
                            for cat in CATEGORIES.values()},
                  missing=[p['place_id'] for p in places if p['precision']=='missing'],
                  held={}, broken=[])
    for sid, item in sources.items():
        p = aliases.get(sid)
        if not item['place_id']:
            report['held'][sid] = item['decision']
            if p:
                report['broken'].append(sid)
            continue
        point = points.get(item['place_id'])
        if (not p or not point or p['place_id'] != item['place_id']
                or p['category'] != CATEGORIES[item['category']]
                or p['map_latitude'] != point['latitude'] or p['map_longitude'] != point['longitude']
                or p['precision'] != point['precision']):
            report['broken'].append(sid)
    if snapshot is not None:
        data = json.loads(Path(snapshot).read_text(encoding='utf-8'))
        items = data['venues'] if isinstance(data, dict) else data
        live = {f"gopaw_{p['category']}_{p['id']}": p for p in items
                if p.get('isActive', True) and p.get('category') in CATEGORIES}
        changed = []
        for sid in sources.keys() & live.keys():
            original = json.loads(sources[sid]['payload_json'])
            if any(original.get(k) != live[sid].get(k) for k in (
                    'googlePlaceId', 'name', 'nameZh', 'address', 'addressZh', 'district',
                    'latitude', 'longitude', 'phone', 'petPolicy')):
                changed.append(sid)
        report.update(new=sorted(live.keys()-sources.keys()), removed=sorted(sources.keys()-live.keys()),
                      changed=sorted(changed))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path)
    result = audit(parser.parse_args().snapshot)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(int(any(result.get(k) for k in ('broken', 'new', 'removed', 'changed'))))
