"""Acceptance checks for branch identity, semantic routing and explicit membership."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pawplan.api.main import app
from pawplan.database.db import get_db_path
from pawplan.database.membership import EVIDENCE, mall_restaurants
from pawplan.database.locations import get_location, search_locations
from pawplan.semantic import park_features


class HybridRetrievalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.path = Path(cls.temp.name) / 'test.db'
        with sqlite3.connect(f'file:{get_db_path()}?mode=ro', uri=True) as src, sqlite3.connect(cls.path) as dst:
            src.backup(dst)
        src.close()
        dst.close()
        env = patch.dict(os.environ, {'PAWPLAN_DB_PATH': str(cls.path), 'PAWPLAN_FORCE_DEV': '1'})
        env.start()
        cls.addClassCleanup(env.stop)
        logging = patch('pawplan.agent.loop.log_event')
        logging.start()
        cls.addClassCleanup(logging.stop)
        cls.client = TestClient(app)
        cls.addClassCleanup(cls.client.close)

    def ask(self, text, selected=None):
        response = self.client.post('/api/chat', json={'message': text, 'selected_place_id': selected})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_map_selected_mall_uses_licences_not_district_or_same_name(self):
        mapped = self.client.get('/api/explore/map', params={'category': 'malls', 'q': '新城市广场'}).json()
        mall = next(r for r in mapped['points'] if r['name_en'] == 'New Town Plaza')
        answer = self.ask('这间商场有什么宠物友善餐厅？', mall['place_id'])
        self.assertEqual(answer['selected_place_id'], mall['place_id'])
        self.assertEqual([t['tool'] for t in answer['tool_trace']], ['get_place', 'mall_restaurants'])
        restaurants = [r for r in answer['places'] if r['category'] == 'restaurants']
        ids = {r['place_id'] for r in restaurants}
        self.assertIn('fehd_2297809777', ids)
        self.assertNotIn('fehd_2297808376', ids)  # Same district, Royal Park Hotel
        self.assertTrue(all('新城市廣場' in r['address'] and r['source_url'] for r in restaurants))
        self.assertEqual(len(ids), len(restaurants))
        self.assertIn('体型', answer['reply'])

    def test_missing_relationship_is_not_inferred(self):
        data = self.ask('这间商场有什么宠物友善餐厅？', 'mall_official_citylink')
        self.assertIn('资料不足', data['reply'])
        self.assertEqual(data['tool_trace'][-1]['result_count'], 0)
        self.assertEqual([p['category'] for p in data['places']], ['malls'])
        self.assertIn('选择具体商场', self.ask('这间商场有什么宠物友善餐厅？')['reply'])

    def test_all_reviewed_links_against_snapshot(self):
        evidence = json.loads(EVIDENCE.read_text())
        raw = json.loads((EVIDENCE.parents[1]/'raw/fehd_dog_restaurants_current.json').read_text())
        source = {r['licence']: r for r in raw['restaurants']}
        used = set()
        for mid, record in evidence['malls'].items():
            mall = get_location(mid)
            result = self.client.get(f'/api/locations/{mid}/restaurants').json()
            self.assertEqual({p['licence_no'] for p in result['restaurants']}, set(record['licences']))
            for p in result['restaurants']:
                licence = p['licence_no']
                if 'parent' in record:
                    self.assertIn(licence, evidence['malls'][record['parent']]['licences'])
                    self.assertRegex(source[licence]['address_en'], r'PHASE (1|I)\b')
                else:
                    self.assertNotIn(licence, used)
                    used.add(licence)
                self.assertEqual(source[licence]['address_tc'].strip(), p['address'].strip())
                if 'parent' in record:
                    mall = get_location(record['parent'])
                self.assertTrue(mall['name_en'].lower() in source[licence]['address_en'].lower()
                                or mall['name_zh'] in source[licence]['address_tc'])

    def test_stale_and_withdrawn_records_are_excluded(self):
        tmp = Path(self.temp.name) / 'stale.db'
        with sqlite3.connect(self.path) as src, sqlite3.connect(tmp) as dst:
            src.backup(dst)
            dst.execute("UPDATE restaurants SET address='Moved' WHERE licence_no='2297809777'")
            dst.execute("UPDATE restaurants SET dog_permission=0 WHERE licence_no='2297804286'")
        src.close()
        dst.close()
        with patch.dict(os.environ, {'PAWPLAN_DB_PATH': str(tmp)}):
            result = mall_restaurants('mall_official_new_town_plaza')
            ids = {p['licence_no'] for p in result['restaurants']}
            self.assertTrue(ids)
            self.assertTrue(ids.isdisjoint({'2297809777', '2297804286'}))
            with sqlite3.connect(tmp) as db:
                db.execute("UPDATE places SET address='New building' WHERE place_id='mall_official_new_town_plaza'")
            db.close()
            self.assertEqual(mall_restaurants('mall_official_new_town_plaza')['count'], 0)

    def test_short_names_bilingual_aliases_and_same_name_branches(self):
        for name in ['围方', '圍方', 'The Wai']:
            data = self.ask(f'{name} 有什么餐厅？')
            self.assertEqual(data['selected_place_id'], 'mall_official_the_wai')
            self.assertEqual(data['tool_trace'][-1]['result_count'], 3)
        self.assertEqual(self.ask('圆方有餐厅吗？')['selected_place_id'], 'mall_official_elements')
        self.assertFalse(self.ask('旺角的围方有餐厅吗')['places'])
        ambiguous = self.ask('灣仔的 Ask for Alonzo 餐廳可以帶狗嗎？')
        self.assertIsNone(ambiguous['selected_place_id'])
        self.assertGreater(len(ambiguous['places']), 1)
        branch = ambiguous['places'][-1]
        self.assertEqual(self.ask(branch['place_id'])['places'][0]['address'], branch['address'])

    def test_service_paraphrases_and_sql_filters(self):
        for prompt, kind in [('沙田哪儿能给狗修毛？', 'groomers'), ('沙田哪里可以打疫苗', 'vets'),
                             ('沙田想带狗逛街', 'malls'), ('Where can I eat with my dog in Sha Tin?', 'restaurants'),
                             ('沙田哪里可以遛狗？', 'parks')]:
            with self.subTest(prompt=prompt):
                data = self.ask(prompt)
                self.assertTrue(data['places'])
                self.assertEqual(data['tool_trace'][0]['retrieval'], 'lsa+sql')
                for row in data['places']:
                    self.assertEqual((row['category'], row['district']), (kind, 'Sha Tin'))
                    self.assertIn('semantic_similarity', row)
        self.assertFalse(search_locations('遛狗', 'vets', '沙田', semantic=True)['places'])
        self.assertFalse(self.ask('哪里可以给狗修毛？')['places'])

    def test_facilities_require_structured_evidence(self):
        data = self.ask('沙田有没有同时有草地和狗厕的公园？')
        self.assertTrue(data['places'])
        for p in data['places']:
            self.assertTrue({'latrine', 'grass'} <= park_features(p))

    def test_geography_uses_only_stored_or_reviewed_coordinates(self):
        center = 'gopaw_vet_1892'
        data = self.ask('附近1公里的兽医诊所', center)
        self.assertTrue(data['places'])
        distances = [p['distance_km'] for p in data['places']]
        self.assertEqual(distances, sorted(distances))
        self.assertLessEqual(max(distances), 1)
        self.assertTrue(all(p['category'] == 'vets' and p['place_id'] != center for p in data['places']))
        self.assertIn('直线', data['reply'])
        self.assertIn('缺少可靠', self.ask('附近有什么公园？', 'fehd_3711800042')['reply'])
        self.assertEqual(self.client.get('/api/locations?radius_km=2').status_code, 422)
        self.assertEqual(self.client.get('/api/locations?center_id=missing').status_code, 404)
        self.assertEqual(self.client.get('/api/locations?center_id=fehd_3711800042').status_code, 422)
        restaurants = self.ask('附近有什么餐厅？', center)['places']
        self.assertTrue(restaurants)
        for row in restaurants:
            self.assertNotEqual(row['place_id'], 'fehd_3711800042')
            self.assertIn(row['precision'], {'building', 'stored_location'})
            self.assertLessEqual(row['distance_km'], 3)
            if row['precision'] == 'building':
                self.assertIsNone(row['latitude'])
                self.assertTrue(row['coordinate_source'].startswith(('https://www.als.gov.hk/', 'https://www.map.gov.hk/')))
                self.assertIn('建筑', row['reason'])

    def test_phase_scope_and_rejected_placeholder_coordinates(self):
        phase = get_location('gopaw_mall_893')
        self.assertEqual(phase['district'], 'Sha Tin')
        self.assertIsNone(phase['latitude'])
        self.assertEqual(phase['coordinate_quality'], 'suspect_coordinates')
        self.assertNotIn(phase['place_id'], [p['place_id'] for p in search_locations(
            category='malls', district='Central/Western')['places']])
        linked = self.ask('新城市广场第一期有哪些餐厅？')
        self.assertEqual(linked['selected_place_id'], phase['place_id'])
        self.assertIn('fehd_2297809777', [p['place_id'] for p in linked['places']])
        self.assertNotIn('fehd_3197802446', [p['place_id'] for p in linked['places']])
