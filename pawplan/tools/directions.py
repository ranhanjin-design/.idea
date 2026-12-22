"""Route requests and destination quality for Google Maps directions."""
import re
from dataclasses import dataclass
from typing import Literal

from pawplan.semantic import fold
from pawplan.tools.explore import map_point

TravelMode = Literal['walking', 'driving', 'transit']
PET_NOTICE = '这是一般交通路线，未核实宠物乘搭资格。携宠乘车前请向相关交通运营商确认。'


@dataclass
class Directions:
    place_id: str
    name: str
    address: str
    destination: str | None
    precision: Literal['stored_location', 'building', 'address', 'missing']
    building: str | None = None
    origin: str = ''
    travel_mode: TravelMode = 'walking'
    notice: str = PET_NOTICE


def destination_for(place, origin='', travel_mode='walking'):
    # Resolve the selected branch again, never route to a jittered district pin.
    point = map_point(place, allow_district=False)
    name = place.get('name_zh') or place.get('name_en') or place['place_id']
    address = (place.get('address') or '').strip()
    precision = point['precision']
    destination = None
    if precision in ('stored_location', 'building'):
        destination = f"{point['map_latitude']},{point['map_longitude']}"
    elif (address and fold(address) not in {'n/a', 'unknown', '-', '地址待补充', '没有记录', '香港', 'hong kong'}
          and '宠物美容店大全' not in fold(address) and '://' not in address):
        precision = 'address'
        destination = f'{name}, {address}'
        if not re.search(r'香港|hong kong', address, re.I):
            destination += ', Hong Kong'
    return Directions(place['place_id'], name, address, destination, precision,
                      point.get('building'), origin, travel_mode)


_INTENT = re.compile(
    r'怎么(?:样)?(?:去|走|到|前往|过去|乘车|坐车)|如何(?:去|到|前往|过去|乘车|坐车)|点样?去|怎样去|'
    r'导航|路线怎么走|带我去|(?:从|由).+(?:出发$|去这|去那|到这|到那|(?:出发|步行|开车|坐车|搭车).*(?:去|到))|'
    r'\b(?:directions?|navigate|route to|take me to|how (?:can |do |should )?(?:i |we )?(?:get|go|walk|drive) (?:there|to)|how to (?:get|go) (?:there|to))\b')
_MODES = {
    'transit': r'巴士|公交|公共交(?:通|具)|地铁|港铁|小巴|轻铁|坐车|搭车|\b(?:transit|bus|train|metro|subway|public transport(?:ation)?|by mtr)\b',
    'driving': r'开车|自驾|驾车|揸车|\b(?:drive|driving|car)\b',
}
# Stop before route verbs so that an origin never participates in branch matching.
_ZH_FROM = re.compile(
    r'[从從由]\s*(.+?)(?=出[发發]|[，,。？?]|怎[么麼樣样]|如何|[點点]去|步行|徒步|开车|開車|驾车|駕車|'
    r'(?:乘坐|坐|搭)(?:公交|巴士|地铁|地鐵|港铁|港鐵|车|車)|前往|去|到|$)')
_EN_FROM = re.compile(
    r'\bfrom\s+(.+?)(?=\s+(?:to|by|via|on foot|using|how|please)\b|[,?!，？]|\.$|$)', re.I)


def route_request(question):
    """Return the editable start, mode and question without its origin, or None."""
    if not _INTENT.search(fold(question)):
        return None
    match = _ZH_FROM.search(question) or _EN_FROM.search(question)
    origin = ''
    remaining = question
    if match:
        origin = match[1].strip()
        remaining = question[:match.start()] + question[match.end():]
        if fold(origin) in {'这里', '当前位置', '我的位置', '我这里', '现在的位置', 'here',
                            'current location', 'my location', 'my current location'}:
            origin = ''
    mode = next((key for key, pattern in _MODES.items() if re.search(pattern, fold(remaining))), 'walking')
    return origin, mode, remaining
