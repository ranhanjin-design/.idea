"""ID-bound mall membership from reviewed FEHD licence records."""
import json
from pathlib import Path

from pawplan.database.db import get_connection
from pawplan.database.locations import get_location, identity_fields
from pawplan.sources import apply_source_metadata, source_identity

EVIDENCE = Path(__file__).resolve().parents[2] / 'data/knowledge/mall_restaurants.json'


def mall_restaurants(mall_id: str) -> dict:
    mall = get_location(mall_id)
    result = {'mall_id': mall_id, 'restaurants': [], 'count': 0, 'status': 'insufficient_evidence'}
    if not mall or mall['category'] != 'malls':
        return {**result, 'status': 'invalid_mall'}
    result['mall_id'] = mall['place_id']
    try:
        evidence = json.loads(EVIDENCE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return result
    if not isinstance(evidence, dict) or not isinstance(evidence.get('malls'), dict):
        return result
    record = evidence['malls'].get(mall['place_id'])
    if (not isinstance(record, dict) or record.get('identity') != source_identity(mall)
            or not isinstance(record.get('licences'), dict)
            or not evidence.get('source_url') or not evidence.get('snapshot')):
        return result

    # The reviewed pairs are shipped alongside the DB. A stale identity,
    # withdrawn licence or a differently located branch must never be shown.
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT r.*, pair.value AS expected_identity
            FROM json_each(?) AS pair JOIN restaurants AS r ON r.licence_no = pair.key
            WHERE r.dog_permission = 1 AND r.district = ?
            ORDER BY r.name_en COLLATE NOCASE, r.restaurant_id
        """, (json.dumps(record['licences']), mall['district'])).fetchall()
        restaurants = []
        for row in apply_source_metadata(conn, 'restaurant', rows):
            if (row.pop('expected_identity') != source_identity(row)
                    or row.get('source_status') == 'unverified'
                    or not row.get('source_url') or not row.get('last_verified_at')):
                continue
            restaurants.append(row)
    finally:
        conn.close()
    if restaurants:
        result.update(status='verified', restaurants=identity_fields(restaurants, 'restaurant'),
                      count=len(restaurants), evidence_url=evidence['source_url'],
                      evidence_snapshot=evidence['snapshot'])
    return result
