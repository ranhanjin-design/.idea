"""Module 2.3. Test route generation without calling an external map service."""
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pawplan.api.main import app
from pawplan.tools.directions import destination_for

PARKVIEW = 'fehd_2297800585'
BRANCH = 'fehd_2297801047'


@patch.dict(os.environ, {'PAWPLAN_FORCE_DEV': '1'})
class DirectionsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        logger = patch('pawplan.agent.loop.log_event')
        self.log = logger.start()
        self.addCleanup(logger.stop)

    def ask(self, message, pid=PARKVIEW):
        response = self.client.post('/api/chat', json={'message': message, 'selected_place_id': pid})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def route(self, pid):
        reply = self.client.get(f'/api/locations/{pid}/directions')
        self.assertEqual(reply.status_code, 200)
        return reply.json()

    def test_map_and_agent_resolve_same_branch_and_building(self):
        for pid in (PARKVIEW, BRANCH):
            reply = self.ask('How can I get there?', pid)
            route = reply['directions']
            self.assertEqual(route, self.route(pid))
            self.assertEqual((route['place_id'], reply['selected_place_id']), (pid, pid))
            self.assertEqual(route['origin'], '')
            self.assertEqual(route['precision'], 'building')
            self.assertEqual(reply['tool_trace'][-1]['tool'], 'get_directions')
            point = reply['places'][0]
            self.assertEqual(route['destination'], f"{point['map_latitude']},{point['map_longitude']}")
        self.assertNotEqual(self.route(PARKVIEW)['destination'], self.route(BRANCH)['destination'])

    def test_origin_mode_and_private_log(self):
        for question, origin, mode in (
            ('我从沙田站出发，怎么去这家餐厅？', '沙田站', 'walking'),
            ('從沙田站出發，怎麼去這家餐廳？', '沙田站', 'walking'),
            ('我从沙田站出发，怎么坐巴士去这里？', '沙田站', 'transit'),
            ('How do I get there from Sha Tin Station by bus?', 'Sha Tin Station', 'transit'),
            ('How do I drive there from St. John’s Cathedral?', 'St. John’s Cathedral', 'driving'),
            ('How can I get to this restaurant from my current location?', '', 'walking'),
            ('从沙田站去这里', '沙田站', 'walking'),
            ('我从沙田站出发', '沙田站', 'walking'),
        ):
            with self.subTest(question=question):
                reply = self.ask(question)
                route = reply['directions']
                self.assertEqual((route['origin'], route['travel_mode']), (origin, mode))
                self.assertEqual(route['place_id'], PARKVIEW)
                self.assertEqual(self.log.call_args.args[0]['user'], '[directions]')
                if mode == 'transit':
                    self.assertIn('未核实宠物乘搭资格', reply['reply'])

    def test_origin_is_not_destination_and_no_guessing(self):
        for text in ('How can I get there?', '从新城市广场出发，怎么去这家餐厅？'):
            data = self.ask(text, None)
            self.assertIsNone(data['directions'])
            self.assertIn('选择目的地', data['reply'])
        ambiguous = self.ask('How do I get to SENSORY ZERO?', None)
        self.assertIsNone(ambiguous['directions'])
        self.assertGreater(len(ambiguous['places']), 1)
        self.assertIsNone(self.ask('这家餐厅允许大型犬吗？')['directions'])

    def test_explicit_new_destination_supersedes_selection(self):
        route = self.ask('How do I get to Parkview from Sha Tin Station?', BRANCH)['directions']
        self.assertEqual(route['place_id'], PARKVIEW)
        self.assertEqual(route['origin'], 'Sha Tin Station')
        self.assertIsNone(self.ask('Directions to NonexistentVenueABC', BRANCH)['directions'])

    def test_quality_and_invalid_ids(self):
        self.assertEqual(self.route('gopaw_vet_1892')['precision'], 'stored_location')
        # Royal Park Hotel now has a reviewed point. The vessel has no fixed location.
        self.assertEqual(self.route('fehd_2297808376')['precision'], 'building')
        address = self.route('fehd_3711800042')
        self.assertEqual(address['precision'], 'address')
        self.assertIn(address['address'], address['destination'])
        self.assertNotIn('22.387', address['destination'])
        missing = destination_for({'place_id': 'test', 'name_en': 'Unknown', 'address': '',
                                   'map_latitude': 22.387, 'map_longitude': 114.195,
                                   'precision': 'district_centroid'})
        self.assertIsNone(missing.destination)
        self.assertEqual(missing.precision, 'missing')
        self.assertEqual(self.client.get('/api/locations/invalid/directions').status_code, 404)
        self.assertEqual(self.client.post('/api/chat', json={'message': '怎么去这里？',
                         'selected_place_id': 'invalid'}).status_code, 404)
