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
        ids = ['fehd_3711800042', 'unknown', 'fehd_3711800042', 'gopaw_vet_1892']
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
        self.assertIn('21:30', self.ask('这里的营业时间是什么？', pid)['reply'])
        for text in ('这里允许大型犬进入吗？', '这里有什么宠物准入规则？'):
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

    def test_park_questions_answer_the_requested_field(self):
        pid = 'lcsd_ipp_030'
        leash = self.ask('我可以把狗绳解开吗？', pid)
        self.assertIn('不能解开狗绳', leash['reply'])
        self.assertIn('须牵绳', leash['reply'])
        with patch('pawplan.tools.hours.lookup', return_value=None):
            hours = self.ask('这里的营业时间是什么？', pid)
        self.assertIn('每日24', hours['reply'])
        size = self.ask('这里允许大型犬进入吗？', 'lcsd_ipp_144')
        self.assertIn('大型犬准入资料不足', size['reply'])
        for result in (leash, hours, size):
            self.assertNotIn('狗糞收集箱', result['reply'])
            self.assertIn(result['places'][0]['source_url'], result['reply'])
        self.assertIn('狗糞收集箱', self.ask('这里有什么设施？', pid)['reply'])
        self.assertIn('资料不足', self.ask('这里有停车场吗？', pid)['reply'])

    def test_open_question_passes_selected_place_to_model(self):
        with patch.dict(os.environ, {'PAWPLAN_FORCE_DEV':'0', 'DEEPSEEK_API_KEY':'stub'}), patch(
                'pawplan.agent.loop.OpenAI') as client:
            create = client.return_value.chat.completions.create
            create.return_value.choices = [Mock(message=Mock(tool_calls=[], content='未记录停车安排。'))]
            result = self.ask('这里有停车场吗？', 'lcsd_ipp_030')
            self.assertEqual(result['reply'], '未记录停车安排。')
            self.assertEqual(result['selected_place_id'], 'lcsd_ipp_030')
            self.assertIn('lcsd_ipp_030', create.call_args.kwargs['messages'][0]['content'])

    def test_complete_lists_ignore_preview_and_model_limits(self):
        from pawplan.tools.search_parks import search_parks
        from pawplan.tools.search_restaurants import search_restaurants
        expected = {r['place_id'] for r in search_parks('Sha Tin', 'inclusive_park')['parks']}
        first = self.ask('沙田有哪些宠物共享公园？')
        self.assertEqual(len(first['places']), 5)
        history = [{'role':'user', 'content':'沙田有哪些宠物共享公园？'},
                   {'role':'assistant', 'content':first['reply'], 'position':first['tool_trace'][-1]['position']}]
        with patch.dict(os.environ, {'PAWPLAN_FORCE_DEV':'0', 'DEEPSEEK_API_KEY':'stub'}), patch(
                'pawplan.agent.loop.OpenAI') as model:
            for q in ('全部列出', 'Show me all of them', '列出沙田所有寵物共享公園', 'List ALL inclusive parks in Sha Tin'):
                data = self.ask(q, history=history)
                self.assertEqual({p['place_id'] for p in data['places']}, expected, q)
                self.assertNotIn('下一页', data['reply'])
                for place in data['places']:
                    self.assertIn(place['name_zh'], data['reply'])
                    self.assertIn('共享公园', place['reason'])
            data = self.ask('列出沙田所有的狗公园并标出其是不是狗共享公园')
            self.assertEqual(len(data['places']), search_parks('Sha Tin')['total_count'])
            self.assertIn('准入待核实', data['reply'])
            data = self.ask('List all restaurants in Wan Chai')
            self.assertEqual(len(data['places']), search_restaurants('Wan Chai')['total_count'])
            self.assertIn(data['places'][-1]['name_en'] or data['places'][-1]['name_zh'], data['reply'])
            model.assert_not_called()

    def test_complete_nearby_keeps_center_and_radius(self):
        pid = 'fehd_2297800585'
        first = self.ask('附近3公里有哪些餐厅？', pid)
        data = self.ask('全部列出', pid, [{'role':'assistant', 'content':first['reply'], 'nearby':first['nearby']}])
        self.assertEqual(data['nearby']['center_id'], pid)
        self.assertEqual(len(data['places']), first['nearby']['total_count'])
        self.assertGreater(len(data['places']), len(first['places']))

    def test_online_hours_match_branch_and_keep_sources_separate(self):
        from pawplan.tools.hours import RECORDS
        week = ' '.join('星期' + d + ': 15:00 – 00:00' for d in '一二三四五六日')
        html = '嘆甜品 地址 新界沙田 大涌橋路20-30號 河畔花園 第一層 1號鋪 電話 12345678 營業時間 ' + week + ' Google 地圖'
        with patch.dict(RECORDS, {}, clear=True), patch('pawplan.tools.hours.download') as download:
            download.return_value = html.replace('1號鋪', '11號鋪')
            self.assertIn('资料不足', self.ask('这里几点关门？', 'fehd_2297809962')['reply'])
            download.return_value = html
            reply = self.ask('What are the opening hours?', 'fehd_2297809962')['reply']
            self.assertIn('15:00 – 00:00', reply)
            self.assertIn('Pawsome Island', reply)
            self.assertIn('fehd.gov.hk', reply)
            self.assertIn('15:00', self.ask('嘆甜品的营业时间是什么？', 'fehd_2297809962')['reply'])
            self.assertEqual(download.call_count, 2)

    def test_failed_park_lookup_uses_existing_hours(self):
        import httpx
        from pawplan.tools.hours import RECORDS
        with patch.dict(RECORDS, {}, clear=True), patch('pawplan.tools.hours.download', side_effect=httpx.ReadTimeout('timeout')):
            self.assertIn('每日24', self.ask('这里几点开放？', 'lcsd_ipp_144')['reply'])
            self.assertIn('2634 0147', self.ask('开放时间', 'lcsd_ipp_138')['reply'])

    def test_phones_follow_branch_and_surface_missing_data(self):
        from pawplan.database.locations import _attach_phone, get_location
        pid = 'fehd_2297809962'
        answer = self.ask('这个店的电话是多少', pid)
        self.assertIn('9035 4105', answer['reply'])
        self.assertEqual(self.mapped([pid])['points'][0]['phone'], '9035 4105')
        changed = dict(get_location(pid), phone=None, address='another branch')
        _attach_phone(changed)
        self.assertIsNone(changed['phone'])
        self.assertIn('电话资料不足', self.ask('联系电话', 'gopaw_park_431')['reply'])
        all_rows = self.ask('List all restaurants in Wan Chai')
        for place in all_rows['places']:
            self.assertIn(place['phone'] or '电话资料不足', all_rows['reply'])

    def test_branch_links_are_shared_by_chat_and_map(self):
        for pid in ('fehd_2297809962', 'fehd_3196800531', 'fehd_2211084426'):
            url = 'https://www.pawsomeisland.com/zh-tw/pages/pet-dining-' + pid.replace('_', '-')
            point = self.mapped([pid])['points'][0]
            self.assertEqual(point['branch_url'], url)
            answer = self.ask('电话是多少？', pid)
            self.assertIn(url, answer['reply'])
            self.assertIn('fehd.gov.hk', answer['reply'])
            self.assertNotIn('/pages/pet-friendly-dining', answer['reply'])
            if point.get('phone'):
                self.assertEqual(point['phone_source_url'], url)
