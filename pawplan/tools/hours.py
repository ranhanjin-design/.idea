"""Public hours: fixed providers only, matched by branch and address."""
import json
import re
from datetime import datetime
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from pawplan.ingestion.park_sources import FACILITY_TYPES, ParkPageParser, park_source_url
from pawplan.sources import source_identity

SNAPSHOT = Path(__file__).resolve().parents[2] / 'data/knowledge/opening_hours.json'
RECORDS = json.loads(SNAPSHOT.read_text(encoding='utf8')) if SNAPSHOT.exists() else {}
HOURS = re.compile(r'营业时间|开放时间|几点|开门|关门|开到|几时开|收铺|打烊|几点关|开业时间|几点开|营业到|几点收|营业吗|hours|opening|open today|when.*(?:open|close)|what time.*(?:open|close)|is .*open')


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden = True

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def compact(s):
    return re.sub(r'\s+', '', s or '').casefold()


def shop_hours(html, place):
    parser = VisibleText()
    parser.feed(html)
    text = ' '.join(' '.join(parser.parts).split())
    prefix, _, schedule = text.partition('營業時間')
    address = prefix.rpartition('地址')[2].split('電話')[0]
    if not place.get('address') or compact(address) != compact(place['address']):
        return None
    if not any(n and compact(n) in compact(prefix) for n in (place.get('name_zh'), place.get('name_en'))):
        return None
    week = schedule.partition('Google')[0].strip()
    entries = re.findall(r'星期([一二三四五六日])[:：]\s*(.*?)(?=星期|$)', week)
    if ''.join(day for day, _ in entries) != '一二三四五六日':
        return None
    period = r'(?:[01]?\d|2[0-3]):[0-5]\d\s*[-–—至]\s*(?:(?:[01]?\d|2[0-3]):[0-5]\d|24:00)'
    values = [v.strip() for _, v in entries]
    if not all(re.fullmatch(rf'(?:{period})(?:[,，、 ]+\s*{period})*|休息|休業|全日營業|24\s*小時營業', v) for v in values):
        return None
    if len(set(values)) == 1:
        return '每日 ' + values[0]
    return '；'.join('周' + day + ' ' + v.strip() for day, v in entries)


def today():
    return datetime.now(ZoneInfo('Asia/Hong_Kong')).date().isoformat()


@lru_cache(maxsize=32)
def download(url, day):
    response = httpx.get(url, timeout=5)
    response.raise_for_status()
    return response.content.decode('utf8')


def lookup(p):
    pid = p['place_id']
    if re.fullmatch(r'fehd_\d{10}', pid) and pid == 'fehd_' + str(p.get('licence_no')):
        url = 'https://www.pawsomeisland.com/zh-tw/pages/pet-dining-' + pid.replace('_', '-')
        provider = 'Pawsome Island'
    elif pid.startswith('lcsd_') and p['place_type'] in FACILITY_TYPES:
        url = park_source_url(p['district'], p['place_type'])
        provider = '康文署'
    else:
        return None
    day = today()
    try:
        html = download(url, day)
    except (httpx.HTTPError, UnicodeError):
        return None
    if provider == '康文署':
        parser = ParkPageParser()
        parser.feed(html)
        matches = [v for v in parser.venues if compact(v.get('場地名稱')) == compact(p['name_zh'])
                   and p.get('address') and compact(v.get('地址')) == compact(p['address'])]
        hours = matches[0].get('開放時間') if len(matches) == 1 else None
        if hours and (len(hours) > 180 or not re.search(r'時|全日|全天|24|：|:', hours)):
            return None
    else:
        hours = shop_hours(html, p)
    if hours:
        return dict(hours=hours, url=url, provider=provider, checked=day, identity=source_identity(p))


def hours_line(p, live=False):
    entry = RECORDS.get(p['place_id'])
    if entry and entry['identity'] != source_identity(p):
        entry = None
    if live and (not entry or (entry['checked'] != today() and entry['provider'] != '新城市广场官网')):
        fresh = lookup(p)
        if fresh:
            RECORDS[p['place_id']] = entry = fresh
    label = '开放时间' if p['category'] == 'parks' else '营业时间'
    if entry:
        return (f"{label}：{entry['hours']}。[{entry['provider']}]({entry['url']})"
                f"（查询日期 {entry['checked']}，常规时间，节假日或有调整）")
    value = p.get('opening_hours') or p.get('opening_hours_json')
    if value and isinstance(value, str) and value.startswith('"'):
        try:
            value = json.loads(value)
        except ValueError:
            return ''
    if value and value not in ('{}', '[]', 'null'):
        return f"{label}（收录记录）：{value}。"
    return ''
