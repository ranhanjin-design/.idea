"""The directory, category maps, and Agent links must resolve the same points."""
import unittest

from fastapi.testclient import TestClient

from pawplan.api.main import app
from pawplan.database.landmarks import distance_reference
from pawplan.database.locations import all_locations


class FullMapTests(unittest.TestCase):
    def test_complete_map_including_address_only_rows(self):
        with TestClient(app) as client:
            directory = {p['place_id']: p for p in all_locations()}
            result = client.get('/api/explore/map?compact=true').json()
            self.assertFalse(result['has_more'])
            self.assertNotIn('places', result)
            self.assertEqual(result['count'], len(directory))
            self.assertEqual(result['total_count'], len(directory))
            self.assertEqual(result['centroid_fallback'], 0)
            points = {p['place_id']: p for p in result['points']}
            self.assertEqual(len(points), len(result['points']))
            self.assertEqual(set(points), set(directory))
            for pid, item in directory.items():
                point = points[pid]
                for field in ('phone', 'phone_source_url', 'branch_url'):
                    self.assertEqual(point.get(field), item.get(field), (pid, field))
                ref = distance_reference(item)
                self.assertEqual(point['precision'], 'stored_location' if ref is item else
                                 'building' if ref else 'missing', pid)
                self.assertEqual((point['map_latitude'], point['map_longitude']),
                                 (ref['latitude'], ref['longitude']) if ref else (None, None), pid)
            self.assertEqual(sum(p['map_latitude'] is not None for p in points.values()),
                             result['mapped_count'])
            self.assertEqual(result['mapped_count'] + result['missing_coordinates'], len(directory))
            for cat in {p['category'] for p in directory.values()}:
                filtered = client.get('/api/explore/map', params={'compact': True, 'category': cat}).json()
                self.assertFalse(filtered['has_more'])
                self.assertEqual({p['place_id']: p for p in filtered['points']},
                                 {pid: p for pid, p in points.items() if p['category'] == cat})

    def test_shared_coordinates_do_not_merge_place_ids(self):
        with TestClient(app) as client:
            points = client.get('/api/explore/map?compact=true').json()['points']
            shared = {}
            for p in points:
                if p['map_latitude'] is not None:
                    shared.setdefault((p['map_latitude'], p['map_longitude']), []).append(p['place_id'])
            ids = next(group for group in shared.values() if len(group) > 1)
            result = client.get('/api/explore/map', params={'ids': ','.join(ids + ids)}).json()
            self.assertEqual([p['place_id'] for p in result['points']], ids)
            self.assertEqual(len({(p['map_latitude'], p['map_longitude']) for p in result['points']}), 1)
