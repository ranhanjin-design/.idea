"""Integration checks on the reviewed directory and canonical map points."""
import json
import os
import unittest
from collections import Counter
from unittest.mock import patch

from fastapi.testclient import TestClient

from pawplan.api.main import app
from pawplan.database.db import get_connection
from pawplan.database.locations import all_locations, get_location
from pawplan.database.map_catalog import apply_catalog, load_catalog
from pawplan.tools.explore import chat_places, explore_map_points, focused_points
from pawplan.tools.search_parks import search_parks


class MapCatalogTests(unittest.TestCase):
    def setUp(self):
        self.db = get_connection()
        self.addCleanup(self.db.close)

    def test_source_coverage_and_unique_aliases(self):
        rows = self.db.execute("SELECT * FROM map_sources WHERE source_name='GoPaw'").fetchall()
        self.assertEqual(Counter(r['category'] for r in rows), dict(park=83, mall=55, groomer=87))
        owners = {}
        for p in all_locations():
            for alias in p['source_ids']:
                self.assertNotIn(alias, owners)
                owners[alias] = p['place_id']
        for r in rows:
            self.assertEqual(owners.get(r['source_id']), r['place_id'])
            if r['decision'] == 'google_place_id':
                data = json.loads(r['payload_json'])
                self.assertTrue(data['googlePlaceId'])
                self.assertEqual(data['googlePlaceId'], data['match_place_id'])
        self.assertNotIn('gopaw_groomer_526', owners)
        self.assertNotIn('gopaw_park_220', owners)

    def test_map_and_chat_use_database_point_for_every_published_source(self):
        rows = self.db.execute("""
            SELECT s.source_id,s.place_id,c.latitude,c.longitude,c.precision,c.source_url
            FROM map_sources s LEFT JOIN map_coordinates c ON c.place_id=s.place_id
            WHERE s.place_id IS NOT NULL
        """).fetchall()
        ids = [r['source_id'] for r in rows]
        result = focused_points(ids)
        self.assertFalse(result['unresolved_ids'])
        cards = chat_places({'mode': 'dev', 'tool_trace': [{'place_ids': ids}]})
        browse = {p['place_id']: p for cat in ('parks','malls','groomers')
                  for p in explore_map_points(cat, limit=800)['points']}
        for items in (cards, result['points'], list(browse.values())):
            by_id = {p['place_id']: p for p in items}
            self.assertEqual(len(by_id), len(items))
            for row in rows:
                point = by_id[row['place_id']]
                self.assertIn(point['precision'], ('building', 'stored_location'))
                self.assertEqual((point['map_latitude'], point['map_longitude'], point['precision'],
                                  point['coordinate_source']), tuple(row)[2:])
                self.assertNotEqual((point['map_latitude'], point['map_longitude']), (22.28, 114.16))
        self.assertNotIn('district_centroid', {p['precision'] for p in browse.values()})

    def test_preserve_branch_and_park_scope(self):
        self.assertEqual(get_location('gopaw_mall_2346')['place_id'], 'gopaw_mall_2670')
        self.assertNotEqual(get_location('gopaw_mall_896')['place_id'], get_location('gopaw_mall_899')['place_id'])
        self.assertNotEqual(get_location('gopaw_groomer_1671')['place_id'], get_location('gopaw_groomer_1605')['place_id'])
        self.assertEqual(get_location('gopaw_park_707')['place_id'], 'lcsd_pg_ZfxFqWO9ZT')
        self.assertEqual(get_location('gopaw_park_447')['place_type'], 'inclusive_park')
        for kind in ('pet_garden', 'inclusive_park'):
            result = search_parks('Sha Tin', kind)
            self.assertTrue(result['parks'])
            self.assertTrue(all(p['park_type'] == kind and 'lcsd.gov.hk' in p['source_url']
                                for p in result['parks']))
        self.assertEqual(get_location('gopaw_park_681')['place_type'], 'community_park')

    def test_changed_address_disables_point_and_alias(self):
        record = dict(get_location('gopaw_groomer_473'))
        record.update(address='Other branch', source_ids=[record['place_id']])
        result = apply_catalog([record], load_catalog(self.db))[0]
        self.assertIsNone(result['latitude'])
        self.assertNotIn('gopaw_groomer_473', result['source_ids'])

    @patch.dict(os.environ, {'PAWPLAN_FORCE_DEV': '1'})
    @patch('pawplan.agent.loop.log_event')
    def test_api_alias_roundtrip(self, _log):
        client = TestClient(app)
        self.addCleanup(client.close)
        for alias in ('gopaw_mall_2343', 'gopaw_groomer_473', 'gopaw_park_681', 'gopaw_park_707'):
            chat = client.post('/api/chat', json={'message':'这里有什么设施？', 'selected_place_id':alias})
            self.assertEqual(chat.status_code, 200, chat.text)
            card = chat.json()['places'][0]
            pins = client.get('/api/explore/map', params={'ids':alias+','+card['place_id']}).json()['points']
            self.assertEqual(len(pins), 1)
            for field in ('place_id','map_latitude','map_longitude','precision'):
                self.assertEqual(card[field], pins[0][field])
            if alias == 'gopaw_park_681':
                self.assertIn('待核实', chat.json()['reply'])
