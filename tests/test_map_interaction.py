"""Round-trip contract for chat cards, lookup depth, and source-bound map points."""
import os
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from pawplan.api.main import app
from pawplan.database.landmarks import building_for

EXAMPLE = 'Recommend three dog-friendly restaurants near Sha Tin Station.'


@patch.dict(os.environ, {'PAWPLAN_FORCE_DEV': '1'})
class MapInteractionTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        logger = patch('pawplan.agent.loop.log_event')
        logger.start()
        self.addCleanup(logger.stop)

    def ask(self, message, selected=None, history=None):
        resp = self.client.post('/api/chat', json={
            'message': message, 'selected_place_id': selected, 'history': history or []})
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def mapped(self, ids):
        return self.client.get('/api/explore/map', params={
            'ids': ','.join(ids), 'category': 'parks', 'district': 'Eastern', 'limit': 1}).json()

    def test_station_cards_and_map_have_identical_ids_positions_and_order(self):
        answer = self.ask(EXAMPLE)
        rows = answer['places']
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({p['building'] for p in rows}), 3)
        ids = [p['place_id'] for p in rows]
        self.assertEqual([p['place_id'] for p in self.ask('沙田站附近推荐三家宠物友善餐厅')['places']], ids)
        self.assertEqual(answer['tool_trace'][0]['place_ids'], ids)
        for card, point in zip(rows, self.mapped(ids)['points'], strict=True):
            self.assertIn(card['place_id'], answer['reply'])
            for k in ('place_id', 'address', 'name_en', 'category', 'precision', 'map_latitude', 'map_longitude'):
                self.assertEqual(card[k], point[k])
            self.assertTrue(card['reason'] and card['source_url'] and card['coordinate_source'])
            self.assertIsNone(card['latitude'])
            self.assertEqual(card['precision'], 'building')
            self.assertLessEqual(card['building_distance_km'], 1)
            self.assertIsNone(building_for(dict(card, address='a changed branch')))
        self.assertEqual(self.mapped([ids[1]])['points'][0]['place_id'], ids[1])

    def test_empty_unknown_and_duplicate_focus_do_not_broaden_search(self):
        ids = ['fehd_2297808376', 'unknown', 'fehd_2297808376', 'gopaw_vet_1892']
        data = self.mapped(ids)
        self.assertEqual(data['unresolved_ids'], ['unknown'])
        self.assertEqual([p['place_id'] for p in data['points']], [ids[0], ids[-1]])
        self.assertIsNone(data['points'][0]['map_latitude'])
        self.assertEqual(data['points'][1]['precision'], 'stored_location')
        self.assertEqual(self.mapped(['unknown'])['points'], [])
        for raw in ('', 'a,,b', ','.join(['a'] * 81)):
            self.assertEqual(self.client.get('/api/explore/map', params={'ids': raw}).status_code, 422)

    def test_selected_followups_and_new_center(self):
        pid = 'fehd_2297800585'
        for text in ('这里允许大型犬进入吗？', '这里有什么宠物准入规则？', '这里的营业时间是什么？'):
            data = self.ask(text, pid)
            self.assertEqual(data['selected_place_id'], pid)
            self.assertEqual(data['tool_trace'][0]['arguments']['place_id'], pid)
            self.assertIn(data['places'][0]['source_url'], data['reply'])
            self.assertIn('资料不足', data['reply'])
        nearby = self.ask('附近有哪些宠物友善设施？', pid)
        self.assertTrue(nearby['places'])
        self.assertEqual(nearby['selected_place_id'], pid)
        self.assertIn('建筑坐标', nearby['reply'])
        self.assertTrue(all(p['place_id'] != pid and p['distance_km'] <= 3 for p in nearby['places']))
        self.assertIsNone(self.ask(EXAMPLE, pid)['selected_place_id'])
        self.assertFalse(self.ask('沙田站附近50米有哪些餐厅？')['places'])
        self.assertFalse(self.ask('Recommend three restaurants near Mong Kok Station.')['places'])

    def test_paged_cards_match_only_displayed_rows(self):
        q = '推荐三家沙田宠物友善餐厅'
        first = self.ask(q)
        position = first['tool_trace'][-1]['position']
        self.assertEqual(len(first['places']), 3)
        second = self.ask('下一页', history=[{'role':'user', 'content':q}, {
            'role':'assistant', 'content':first['reply'], 'position':position}])
        self.assertTrue(second['places'])
        for page in (first, second):
            self.assertEqual([p['place_id'] for p in page['places']], page['tool_trace'][-1]['place_ids'])
            for p in page['places']:
                self.assertIn(p['licence_no'], page['reply'])
        self.assertTrue(set(first['tool_trace'][-1]['place_ids']).isdisjoint(second['tool_trace'][-1]['place_ids']))

    def test_model_only_maps_cited_tool_results(self):
        tool = Mock()
        tool.function.name = 'search_restaurants'
        tool.function.arguments = '{"district":"Sha Tin"}'
        tool.id = 'one'
        step, end = Mock(), Mock()
        step.choices = [Mock(message=Mock(tool_calls=[tool]))]
        end.choices = [Mock(message=Mock(tool_calls=[], content=(
            '2+2 Cafe & Bar [[place:fehd_2297808376]] [[place:gopaw_vet_1892]] [[place:invented]]')))]
        with patch.dict(os.environ, {'PAWPLAN_FORCE_DEV':'0', 'DEEPSEEK_API_KEY':'stub'}), \
                patch('pawplan.agent.loop.OpenAI') as client:
            client.return_value.chat.completions.create.side_effect = [step, end]
            answer = self.ask('沙田有哪些带狗餐厅？')
        self.assertEqual(answer['mode'], 'deepseek')
        self.assertNotIn('[[place:', answer['reply'])
        self.assertEqual([p['place_id'] for p in answer['places']], ['fehd_2297808376'])
