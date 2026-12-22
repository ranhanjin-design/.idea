"""Module 1 acceptance: shared IDs, branch identity and honest coordinates."""
import os
import random
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from pawplan.api.main import app
from pawplan.database.db import SCHEMA_SQL, get_db_path
from pawplan.database.locations import all_locations, get_location, search_locations
from pawplan.tools.locations import get_place
from pawplan.tools.explore import explore_map_points


class LocationAcceptanceTests(unittest.TestCase):
    def setUp(self):
        import pawplan.agent.logutil as logs
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        log_patch = patch.object(logs, 'LOG_DIR', Path(self.temp.name) / 'logs')
        log_patch.start(); self.addCleanup(log_patch.stop)

    def test_ten_seeded_random_map_agent_records_across_five_categories(self):
        rng = random.Random(20261221)
        for category in ('restaurants', 'parks', 'malls', 'vets', 'groomers'):
            mapped = explore_map_points(category, limit=800)['points']
            self.assertGreaterEqual(len(mapped), 2)
            for point in rng.sample(mapped, 2):
                with self.subTest(place_id=point['place_id']):
                    response = TestClient(app).post('/api/chat', json={
                        'message': '这个地点的宠物准入规则是什么？', 'selected_place_id': point['place_id']})
                    self.assertEqual(response.status_code, 200)
                    payload = response.json()
                    self.assertEqual(payload['selected_place_id'], point['place_id'])
                    self.assertEqual(payload['tool_trace'][0]['tool'], 'get_place')
                    agent = payload['places'][0]
                    for field in ('place_id', 'name_en', 'name_zh', 'category', 'address', 'latitude', 'longitude', 'coordinate_quality', 'source_url', 'last_verified_at'):
                        self.assertEqual(point[field], agent[field], field)

    def test_mixed_map_does_not_hide_smaller_categories(self):
        points = explore_map_points('all', limit=10)['points']
        self.assertEqual({p['category'] for p in points}, {'restaurants', 'parks', 'malls', 'vets', 'groomers'})
        self.assertEqual(len(points), 10)

    def test_legacy_tools_share_ids_and_coordinates(self):
        from pawplan.tools.search_parks import search_parks
        from pawplan.tools.search_places import search_places
        from pawplan.tools.search_restaurants import search_restaurants
        for rows in (search_parks('Sha Tin')['parks'], search_places('Sha Tin', 'mall')['places'], search_restaurants('Sha Tin')['restaurants']):
            for r in rows[:10]:
                canonical = get_place(r['place_id'])['place']
                for key in ('latitude', 'longitude', 'place_id'):
                    self.assertEqual(r[key], canonical[key])

    def test_api_id_and_name_lookup(self):
        client = TestClient(app)
        sample = next(r for r in all_locations() if r.get('name_en'))
        response = client.get('/api/locations/' + sample['place_id'])
        self.assertEqual(response.status_code, 200)
        found = client.get('/api/locations', params={'q': sample['name_en'], 'district': sample['district'], 'limit': 100}).json()
        self.assertIn(sample['place_id'], [r['place_id'] for r in found['places']])
        self.assertEqual(client.get('/api/locations/not-a-real-id').status_code, 404)
        self.assertEqual(client.get('/api/locations?bbox=nan,0,1,2').status_code, 422)


class IsolatedIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(os.environ, {'PAWPLAN_DB_PATH': str(Path(self.temp.name) / 'places.db'), 'PAWPLAN_FORCE_DEV': '1'})
        self.env.start(); self.addCleanup(self.env.stop)
        import pawplan.agent.logutil as logs
        log_patch = patch.object(logs, 'LOG_DIR', Path(self.temp.name) / 'logs')
        log_patch.start(); self.addCleanup(log_patch.stop)
        db = sqlite3.connect(get_db_path()); db.executescript(SCHEMA_SQL)
        for pid, en, zh, address, lat, lon in [
            ('branch_a', 'Happy Mall', '快樂商場', '1 Main Street', None, None),
            ('branch_a_dup', 'HAPPY MALL', '快樂商場', '1 Main Street', None, None),
            ('branch_b', 'Happy Mall', '快樂商場', '2 Main Street', 22.4, 114.2),
            ('centroid', 'Central Mall', '中心商場', '3 Main Street', 22.3870, 114.1950),
        ]:
            db.execute('INSERT INTO places (place_id,place_type,name_en,name_zh,district,address,latitude,longitude,source_url,source_name,last_verified_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                       (pid, 'mall', en, zh, 'Sha Tin', address, lat, lon, 'https://example.org/rules', 'mall_official', '2026-12-21'))
        db.commit(); db.close()

    def test_exact_duplicates_merge_but_same_name_branches_do_not(self):
        result = search_locations('happy mall')
        self.assertEqual(result['total_count'], 2)
        self.assertEqual(get_location('branch_a_dup')['place_id'], 'branch_a')
        self.assertEqual(search_locations('快樂商場')['total_count'], 2)
        self.assertEqual(search_locations('ＨＡＰＰＹ ＭＡＬＬ')['total_count'], 2)
        self.assertEqual(search_locations('Happy Mall', district='Wan Chai')['count'], 0)
        self.assertEqual(search_locations('Happy Mall', category='vets')['count'], 0)

    def test_missing_and_centroid_coordinates_never_become_precise(self):
        self.assertIsNone(get_location('branch_a')['latitude'])
        c = get_location('centroid')
        self.assertEqual(c['coordinate_quality'], 'district_centroid')
        self.assertIsNone(c['latitude'])
        points = explore_map_points('malls')['points']
        centroid = next(p for p in points if p['place_id'] == 'centroid')
        self.assertEqual(centroid['precision'], 'missing')
        self.assertIsNone(centroid['map_latitude'])
        self.assertIsNone(centroid['map_longitude'])
        results = search_locations(bbox=(22.0, 114.0, 22.6, 114.4))
        self.assertEqual([r['place_id'] for r in results['places']], ['branch_b'])

    def test_named_agent_clarifies_branch_and_does_not_infer_mall_restaurants(self):
        from pawplan.tools.locations import named_place_answer
        answer = named_place_answer('Happy Mall 可以带狗吗？')
        self.assertIn('确认分店', answer['reply'])
        self.assertEqual(len(answer['places']), 2)
        answer = named_place_answer('1 Main Street 的 Happy Mall 有什么餐厅？')
        self.assertEqual(len(answer['places']), 1)
        self.assertIn('没有经过核实的商场内部餐厅关联数据', answer['reply'])
        self.assertIsNone(get_place('branch_a')['related_restaurants'])
        self.assertIsNone(named_place_answer('不存在的商场'))

    def test_chat_uses_shared_registry_without_requiring_category_word(self):
        import pawplan.agent.logutil as logs
        with patch.object(logs, 'LOG_DIR', Path(self.temp.name) / 'logs'):
            result = TestClient(app).post('/api/chat', json={'message': 'Happy Mall'}).json()
        self.assertEqual(result['mode'], 'location')
        self.assertEqual({p['place_id'] for p in result['places']}, {'branch_a', 'branch_b'})
        self.assertIn('确认分店', result['reply'])

    def test_selected_id_overrides_name_and_persists_through_followups(self):
        client = TestClient(app)
        history = []
        for message in ['Happy Mall 可以带狗吗？', '这家商场的开放时间？', '这里允许大型犬吗？']:
            response = client.post('/api/chat', json={'message': message, 'history': history, 'selected_place_id': 'branch_b'})
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertEqual(data['selected_place_id'], 'branch_b')
            self.assertEqual([p['place_id'] for p in data['places']], ['branch_b'])
            self.assertIn('2 Main Street', data['reply'])
            self.assertNotIn('1 Main Street', data['reply'])
            self.assertEqual(data['tool_trace'][0]['arguments']['place_id'], 'branch_b')
            history.extend([{'role': 'user', 'content': message}, {'role': 'assistant', 'content': data['reply']}])
        switched = client.post('/api/chat', json={'message': '这里的规则？', 'history': history, 'selected_place_id': 'branch_a'})
        self.assertEqual(switched.json()['selected_place_id'], 'branch_a')
        cleared = client.post('/api/chat', json={'message': 'Happy Mall 可以带狗吗？', 'history': history, 'selected_place_id': None}).json()
        self.assertIsNone(cleared['selected_place_id'])
        self.assertEqual(len(cleared['places']), 2)

    def test_invalid_id_never_falls_back_to_name_and_duplicate_id_resolves(self):
        client = TestClient(app)
        invalid = client.post('/api/chat', json={'message': 'Happy Mall', 'selected_place_id': 'missing'})
        self.assertEqual(invalid.status_code, 404)
        duplicate = client.post('/api/chat', json={'message': '这里可以带狗吗？', 'selected_place_id': 'branch_a_dup'}).json()
        self.assertEqual(duplicate['selected_place_id'], 'branch_a')
        self.assertEqual(duplicate['places'][0]['address'], '1 Main Street')
        self.assertEqual(client.post('/api/chat', json={'message': 'Happy Mall', 'selected_place_id': ''}).status_code, 422)

    def test_selected_id_is_used_with_paid_model_configured_too(self):
        with patch.dict(os.environ, {'PAWPLAN_FORCE_DEV': '0', 'DEEPSEEK_API_KEY': 'not-a-real-key'}), patch('pawplan.agent.loop.OpenAI', side_effect=AssertionError('must retrieve by ID first')), patch('pawplan.agent.loop.named_place_answer', side_effect=AssertionError('must not match names')):
            data = TestClient(app).post('/api/chat', json={'message': '这里可以带狗吗？', 'selected_place_id': 'branch_b'}).json()
        self.assertEqual(data['tool_trace'][0]['tool'], 'get_place')
        self.assertEqual(data['places'][0]['place_id'], 'branch_b')

    def test_reviewed_language_aliases_are_branch_bound_and_stale_aliases_ignored(self):
        from scripts.add_location_alias import add_alias
        add_alias('branch_b', 'Happy Shopping Centre', 'https://example.org/branch-b')
        self.assertEqual([p['place_id'] for p in search_locations('Happy Shopping Centre')['places']], ['branch_b'])
        english = TestClient(app).post('/api/chat', json={'message': 'Happy Shopping Centre'}).json()
        chinese = TestClient(app).post('/api/chat', json={'message': '快樂商場', 'selected_place_id': 'branch_b'}).json()
        self.assertEqual(english['selected_place_id'], chinese['selected_place_id'])
        db = sqlite3.connect(get_db_path())
        db.execute("UPDATE places SET address='9 New Street' WHERE place_id='branch_b'")
        db.commit(); db.close()
        self.assertEqual(search_locations('Happy Shopping Centre')['count'], 0)

    def test_conflicting_phone_records_at_same_address_are_not_auto_merged(self):
        db = sqlite3.connect(get_db_path())
        db.execute("UPDATE places SET phone='11111111' WHERE place_id='branch_a'")
        db.execute("UPDATE places SET phone='22222222' WHERE place_id='branch_a_dup'")
        db.commit(); db.close()
        self.assertEqual(search_locations('Happy Mall')['total_count'], 3)

    def test_reviewed_translation_can_link_duplicate_source_records_without_linking_other_branch(self):
        from scripts.add_location_alias import add_alias
        db = sqlite3.connect(get_db_path())
        db.execute("UPDATE places SET name_zh=NULL WHERE place_id='branch_b'")
        db.execute("INSERT INTO places (place_id,place_type,name_zh,district,address,source_url,source_name,last_verified_at) VALUES ('translated','mall','快樂購物中心','Sha Tin','2 Main Street','https://example.org/branch-b','mall_official','2026-12-21')")
        db.commit(); db.close()
        self.assertEqual(get_location('translated')['place_id'], 'translated')
        add_alias('branch_b', '快樂購物中心', 'https://example.org/branch-b')
        self.assertEqual(get_location('translated')['place_id'], 'branch_b')
        translated = search_locations('快樂購物中心')['places']
        self.assertEqual([p['place_id'] for p in translated], ['branch_b'])
        self.assertEqual(get_location('branch_a')['place_id'], 'branch_a')
        mapped = {p['place_id']: p for p in explore_map_points('malls')['points']}
        self.assertIn('branch_b', mapped)
        self.assertNotIn('translated', mapped)
        response = TestClient(app).post('/api/chat', json={'message': '可以带狗吗？', 'selected_place_id': 'translated'}).json()
        self.assertEqual(response['selected_place_id'], mapped['branch_b']['place_id'])
