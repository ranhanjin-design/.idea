"""Read-only Module 1 consistency checks with a reproducible 10-place sample.
Run from the project root: python -m scripts.module1_check --output docs/module1_validation.json
"""
import argparse
import json
import random
from pathlib import Path
from pawplan.database.locations import all_locations
from pawplan.tools.explore import explore_map_points
from fastapi.testclient import TestClient
from pawplan.api.main import app
from unittest.mock import patch
import tempfile
import pawplan.agent.logutil as logs


def check():
    rng = random.Random(20261221)
    fields = ('place_id', 'name_en', 'name_zh', 'category', 'address', 'latitude', 'longitude',
              'coordinate_quality', 'source_url', 'last_verified_at')
    cases = []
    for category in ('restaurants', 'parks', 'malls', 'vets', 'groomers'):
        points = explore_map_points(category, limit=800)['points']
        for point in rng.sample(points, 2):
            with tempfile.TemporaryDirectory() as tmp, patch.object(logs, 'LOG_DIR', Path(tmp)):
                response = TestClient(app).post('/api/chat', json={
                    'message': '这个地点有什么宠物准入规则？', 'selected_place_id': point['place_id']})
            payload = response.json()
            agent = payload['places'][0]
            mismatches = [key for key in fields if point.get(key) != agent.get(key)]
            cases.append({'place_id': point['place_id'], 'category': category,
                          'passed': response.status_code == 200 and payload['selected_place_id'] == point['place_id'] and not mismatches, 'mismatches': mismatches,
                          'chat_selected_place_id': payload['selected_place_id'], 'tool_trace': payload['tool_trace'],
                          'map': {key: point.get(key) for key in fields},
                          'agent': {key: agent.get(key) for key in fields}})
    registry = all_locations()
    qualities = {}
    for p in registry:
        counts = qualities.setdefault(p['category'], {})
        counts[p['coordinate_quality']] = counts.get(p['coordinate_quality'], 0) + 1
    examples = []
    with tempfile.TemporaryDirectory() as tmp, patch.object(logs, 'LOG_DIR', Path(tmp)):
        client = TestClient(app)
        for mid in ('mall_official_new_town_plaza', 'gopaw_mall_893', 'mall_official_the_wai',
                    'mall_official_elements', 'mall_official_citylink'):
            req = {'message': '这间商场有什么宠物友善餐厅？', 'selected_place_id': mid}
            response = client.post('/api/chat', json=req)
            response.raise_for_status()
            answer = response.json()
            examples.append({'request': req, 'selected_place_id': answer['selected_place_id'],
                             'tool_trace': answer['tool_trace'],
                             'restaurant_ids': [p['place_id'] for p in answer['places']
                                                if p['category'] == 'restaurants']})
        client.close()
    return {'sample_seed': 20261221, 'sample_count': len(cases),
            'passed': all(c['passed'] for c in cases), 'cases': cases,
            'mall_queries': examples, 'canonical_place_count': len(registry), 'coordinate_quality_counts': qualities,
            'note': 'Consistency is not accuracy verification. Missing and district-centroid coordinates are null; approximate map display coordinates are separate.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    result = check()
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f"{sum(c['passed'] for c in result['cases'])}/{result['sample_count']} consistency checks passed")
    raise SystemExit(0 if result['passed'] else 1)
