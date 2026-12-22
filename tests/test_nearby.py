"""Module 3 regression checks on the local catalog. No external route or model API."""
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pawplan.api.main import app
from pawplan.agent.loop import _dispatch_tool
from pawplan.database.locations import get_location, distance_km
from pawplan.database.landmarks import building_for
from pawplan.tools.nearby import find_nearby

CENTER = 'fehd_2297800585'


@patch.dict(os.environ, {'PAWPLAN_FORCE_DEV': '1'})
class NearbyTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        logger = patch('pawplan.agent.loop.log_event')
        logger.start()
        self.addCleanup(logger.stop)

    def ask(self, question, center=CENTER, previous=None):
        history = [] if not previous else [{'role': 'assistant', 'content': previous['reply'],
                                            'nearby': previous['nearby']}]
        response = self.client.post('/api/chat', json={
            'message': question, 'selected_place_id': center, 'history': history})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_four_categories_use_same_origin_and_sort_by_haversine(self):
        origin = building_for(get_location(CENTER))
        for category, question in (
            ('parks', '这家餐厅附近有没有狗公园？'), ('vets', '附近有没有兽医诊所？'),
            ('groomers', '附近有没有宠物美容店？'), ('restaurants', '附近有没有宠物友善餐厅？')
        ):
            with self.subTest(category=category):
                data = self.ask(question)
                self.assertEqual(data['selected_place_id'], CENTER)
                self.assertEqual(data['nearby']['center_id'], CENTER)
                self.assertEqual(data['nearby']['center_precision'], 'building')
                self.assertEqual(data['tool_trace'][-1]['tool'], 'find_nearby')
                self.assertIn('实际步行或驾车距离', data['reply'])
                places = data['places']
                self.assertGreater(len(places), 1)
                ids = [p['place_id'] for p in places]
                self.assertNotIn(CENTER, ids)
                self.assertEqual(len(set(ids)), len(ids))
                self.assertEqual(ids, data['tool_trace'][-1]['place_ids'])
                distances = [p['distance_km'] for p in places]
                self.assertEqual(distances, sorted(distances))
                for p in places:
                    self.assertEqual(p['category'], category)
                    self.assertIn(p['precision'], {'building', 'stored_location'})
                    self.assertTrue(p['reason'] and p['facility_summary'] and p['category_label'])
                    expected = distance_km((origin['latitude'], origin['longitude']),
                                           (p['map_latitude'], p['map_longitude']))
                    self.assertLessEqual(expected, 3)
                    self.assertAlmostEqual(p['distance_km'], expected, delta=0.00051)

    def test_park_types_feature_filter_and_strict_request(self):
        data = self.ask('Are there dog parks near this restaurant?')
        self.assertTrue(data['nearby']['alternative'])
        self.assertIn('共享公园', data['reply'])
        self.assertTrue(all(p['place_type'] == 'inclusive_park' for p in data['places']))
        first = data['places'][0]
        self.assertEqual(first['place_id'], 'lcsd_ipp_144')
        self.assertIn('飲水設施', first['facility_summary'])
        self.assertIn('csdi.gov.hk', first['coordinate_source'])
        self.assertFalse(self.ask('附近3公里只要专用狗公园')['places'])
        dedicated = self.ask('附近5公里有哪些狗公园？')
        self.assertTrue(dedicated['places'])
        self.assertTrue(all(p['place_type'] == 'pet_garden' for p in dedicated['places']))
        filtered = self.ask('附近有狗厕和草地的公园吗？')
        self.assertTrue(filtered['places'])
        for p in filtered['places']:
            self.assertIn('草坪', p['facility_summary'])
            self.assertIn('狗廁', p['facility_summary'])

    def test_followups_and_change_of_center(self):
        parks = self.ask('附近的宠物公园')
        closer = self.ask('那1公里呢？', previous=parks)
        self.assertLess(len(closer['places']), len(parks['places']))
        vets = self.ask('那兽医诊所呢？', previous=closer)
        self.assertEqual(vets['nearby']['radius_km'], 1)
        self.assertEqual(vets['nearby']['category'], 'vets')
        self.assertTrue(vets['places'])
        self.assertTrue(all(p['distance_km'] <= 1 for p in vets['places']))
        changed = self.ask('附近的美容店', 'lcsd_ipp_144', vets)
        self.assertEqual(changed['nearby']['center_id'], 'lcsd_ipp_144')
        self.assertEqual(changed['nearby']['radius_km'], 3)
        self.assertEqual(changed['nearby']['center_precision'], 'stored_location')
        self.assertEqual(self.ask('附近500米的公园')['nearby']['radius_km'], .5)

    def test_map_adds_distinct_center_and_preserves_ranks(self):
        for query in ('附近的宠物公园', '附近有哪些餐厅'):
            data = self.ask(query)
            ids = [p['place_id'] for p in data['places']]
            response = self.client.get('/api/explore/map', params={
                'center_id': CENTER, 'ids': ','.join(ids + [CENTER, ids[0], 'gone'])}).json()
            self.assertEqual(response['unresolved_ids'], ['gone'])
            self.assertEqual([p['place_id'] for p in response['points']], [CENTER, *ids])
            self.assertTrue(response['points'][0]['is_center'])
            for rank, point in enumerate(response['points'][1:], 1):
                self.assertEqual(point['nearby_rank'], rank)
                self.assertEqual(point['distance_km'], data['places'][rank-1]['distance_km'])

    def test_missing_coordinates_and_invalid_filters(self):
        missing = 'fehd_2297808376'
        self.assertIn('缺少可靠', self.ask('附近有公园吗？', missing)['reply'])
        self.assertEqual(self.client.get(f'/api/locations/{missing}/nearby').status_code, 422)
        self.assertEqual(self.client.get('/api/locations/not-a-place/nearby').status_code, 404)
        self.assertEqual(self.client.get('/api/explore/map?ids=lcsd_ipp_144&center_id=missing').status_code, 404)
        for params in ({'radius_km': 0}, {'radius_km': -1}, {'radius_km': 101}, {'limit': 0}, {'category':'bogus'}):
            self.assertEqual(self.client.get(f'/api/locations/{CENTER}/nearby', params=params).status_code, 422)
        self.assertFalse(find_nearby(CENTER, 'groomers', radius_km=.1)['places'])

    def test_tool_and_api_agree(self):
        args = {'category': 'vets', 'radius_km': 1, 'limit': 3}
        response = self.client.get(f'/api/locations/{CENTER}/nearby', params=args)
        self.assertEqual(response.status_code, 200)
        tool = _dispatch_tool('find_nearby', dict(center_id=CENTER, **args))
        self.assertEqual(response.json(), tool)
        self.assertTrue(tool['count'])
        self.assertAlmostEqual(distance_km((0, 0), (0, 1)), 111.195, places=3)
