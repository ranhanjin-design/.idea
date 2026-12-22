"""Refresh published Hong Kong branch phones: python -m scripts.import_phones."""
import json
import re
from pathlib import Path
from urllib.parse import urljoin

import httpx

from pawplan.database.locations import all_locations
from pawplan.sources import source_identity
from pawplan.tools.hours import compact, today

INDEX = 'https://www.pawsomeisland.com/zh-tw/pages/pet-friendly-dining'
OUTPUT = Path(__file__).resolve().parents[1] / 'data/knowledge/phones.json'


def directory():
    url = INDEX + '?region=hk'
    seen = set()
    with httpx.Client(timeout=20) as client:
        while url:
            if url in seen or len(seen) >= 12 or url.split('?')[0] != INDEX:
                raise ValueError('Unexpected directory pagination')
            seen.add(url)
            html = client.get(url).raise_for_status().text
            linked = set(re.findall(r'href="/zh-tw/pages/pet-dining-fehd-(\d+)"', html))
            for raw in re.findall(r'data-modal-payload>(.*?)</script>', html, re.S):
                row = json.loads(raw)
                if row.get('licence_no') in linked and row.get('listed_in_source'):
                    yield row
            link = re.search(r'href="([^"]+)" data-next-page', html)
            url = urljoin(INDEX, link[1]) if link else None


def same_branch(p, row):
    if not p or p['place_id'] != 'fehd_' + row['licence_no']:
        return None
    if not p.get('address') or compact(p['address']) != compact(row.get('address_local')):
        return None
    if not any(p.get(a) and compact(p[a]) == compact(row.get(b))
               for a, b in [('name_zh', 'name_local'), ('name_en', 'name')]):
        return None
    return True


def parse_phone(row):
    digits = re.sub(r'[\s-]', '', row.get('phone') or '').removeprefix('+852')
    if re.fullmatch(r'[2-9]\d{7}', digits):
        return digits[:4] + ' ' + digits[4:]


def main():
    places = {p['licence_no']: p for p in all_locations('restaurants')}
    records = {}
    total = 0
    for row in directory():
        total += 1
        p = places.get(row['licence_no'])
        if same_branch(p, row):
            phone = parse_phone(row)
            pid = p['place_id']
            if pid in records and records[pid]['phone'] != phone:
                raise ValueError('Conflicting phones: ' + pid)
            records[pid] = dict(phone=phone, identity=source_identity(p))
    print('Directory:', total, 'Branches:', len(records), 'Phones:', sum(bool(r['phone']) for r in records.values()))
    if total < len(places) * .8 or not records:
        raise ValueError('Incomplete directory')
    old = json.loads(OUTPUT.read_text())['records'] if OUTPUT.exists() else {}
    if any(v.get('phone') and not records.get(k, {}).get('phone') for k, v in old.items()):
        raise ValueError('Previously matched phones missing; review before replacing')
    payload = dict(source=INDEX, checked=today(), records=records)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


if __name__ == '__main__':
    main()
