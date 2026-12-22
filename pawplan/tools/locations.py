"""Resolve identity before answering questions about a specific branch."""
import re

from pawplan.agent.catalog import requested_count
from pawplan.tools.directions import destination_for, route_request
from pawplan.tools.nearby import find_nearby, LABELS as NEARBY_LABELS
from pawplan.database.landmarks import LANDMARKS, building_for, distance_reference
from pawplan.database.locations import distance_km
from pawplan.agent.intent import complementary_place_type, is_park_query, is_restaurant_query
from pawplan.database.locations import all_locations, get_location, name_key, search_locations
from pawplan.database.membership import mall_restaurants
from pawplan.normalize import detect_district_in_text, detect_cuisine_in_text
from pawplan.semantic import fold, semantic_intent

LABELS = {'restaurants': '获准带狗食肆', 'parks': '宠物公园', 'malls': '商场',
          'groomers': '宠物美容店', 'vets': '兽医诊所'}
FEATURES = {'grass': '草地', 'latrine': '狗厕', 'water': '饮水设施'}
NEAR = re.compile(r'附近|周边|周围|最近的|半径|邻近|closest|nearest|around|\bnear(?:by)?\b|\bwithin\b|公里|千米|\bkm\b')
DINING = re.compile(r'餐厅|食肆|餐馆|饭店|吃饭|用餐|吃东西|吃的|吃什么|饮食|美食|咖啡|饭馆|食饭|食嘢|\b(?:restaurants?|cafes?|dining|eat|food|dine|eateries)\b')
MALL = re.compile(r'商场|购物中心|\bmall\b|shopping cent(?:re|er)')
RADIUS = re.compile(r'(-?\d+(?:\.\d+)?|[一二两三四五六七八九十])\s*(公里|千米|米|km\b|kilomet(?:er|re)s?\b|m\b|met(?:er|re)s?\b)')


def get_place(place_id: str) -> dict:
    place = get_location(place_id)
    if not place:
        return {'count': 0, 'place': None, 'error': 'place_not_found'}
    return {'count': 1, 'place': place, 'related_restaurants': None,
            'relationship_note': '请用 mall_restaurants 按商场 ID 核对餐厅。' if place['category'] == 'malls' else None}


def find_places(query='', category=None, district=None, limit=20, center_id=None, radius_km=None):
    options = {}
    if center_id:
        center = get_location(center_id)
        reference = distance_reference(center) if center else None
        if not reference:
            return {'count': 0, 'places': [], 'error': 'missing_center_coordinates'}
        options = dict(origin=(reference['latitude'], reference['longitude']), exclude_id=center['place_id'])
        if radius_km is None:
            radius_km = 3
    district = district or detect_district_in_text(query)
    limit = max(1, min(limit, 100))
    # Never let a category similarity replace a specific name such as "Happy Mall".
    exact = search_locations(query, category, district, limit, radius_km=radius_km, **options)
    if exact['count'] or exact.get('error') or not query or not _activity_query(query):
        return exact
    return search_locations(query, category, district, limit, radius_km=radius_km, semantic=True, **options)


def _activity_query(text):
    return bool(re.search(r'哪里|哪儿|哪家|哪间|哪裏|哪裡|有没有|哪些|有什么|想|帮|给|带狗|附近|推荐|找|可以|能去|'
                          r'洗澡|遛狗|修毛|剪毛|看病|看诊|打针|疫苗|逛街|吃饭|用餐|草地|狗厕|饮水|'
                          r'\b(where|find|want|need|looking|nearby|places|haircut|grooming|vet|vets|walk|run|dine|eat)\b',
                          fold(text)))


def _category(text):
    if is_park_query(text) or re.search(r'\b(?:(?:dog|pet) parks?|pet gardens?)\b', text):
        return 'parks'
    if DINING.search(text):
        return 'restaurants'
    kind = complementary_place_type(text)
    return {'mall': 'malls', 'clinic': 'vets', 'groomer': 'groomers'}.get(kind)


def _name(p):
    return ' / '.join(dict.fromkeys(n for n in (p.get('name_zh'), p.get('name_en'))
                                     if n and n in p['aliases'])) or p['place_id']


def _source(p):
    date = p.get('last_verified_at') or '未提供'
    if p.get('place_type') == 'community_park':
        return f"[GoPaw 社区资料]({p['source_url']})（收录日期 {date}），宠物准入及范围待核实"
    return f"来源 [地点资料]({p['source_url']})（核实日期 {date}）" if p.get('source_url') else '来源资料不足'


def _response(reply, trace, places=(), selected=None):
    return {'reply': reply, 'mode': 'location', 'tool_trace': trace,
            'places': list(places), 'selected_place_id': selected}


def _listing(places):
    lines = []
    for i, p in enumerate(places, 1):
        distance = f" · {p['reason']}" if p.get('distance_label') else ''
        facilities = f"\n   设施与服务 · {p['facility_summary']}" if p.get('facility_summary') else ''
        lines.append(f"{i}. **{_name(p)}**{distance}{facilities}\n   {p.get('address') or '地址未收录'}"
                     f"\n   地点 ID {p['place_id']} · {_source(p)}")
    return '\n'.join(lines)


def _mall_answer(mall, trace, text):
    mid = mall['place_id']
    links = mall_restaurants(mid)
    trace.append({'tool': 'mall_restaurants', 'arguments': {'mall_id': mid},
                  'result_count': links['count'], 'status': links['status']})
    header = f"**{_name(mall)}** · 地点 ID {mid}\n{mall.get('address') or '地址未收录'}\n{_source(mall)}"
    if not links['count']:
        return _response(header + '\n\n资料不足。没有经过核实的商场内部餐厅关联数据，无法确认有哪些店可带狗进入。'
                         '这不代表商场内没有这类餐厅。', trace, [mall], mid)
    restaurants = links['restaurants']
    cuisine = detect_cuisine_in_text(text)
    if cuisine:
        from pawplan.tools.search_restaurants import search_restaurants
        filtered = search_restaurants(mall['district'], cuisine=cuisine)
        allowed = {r['place_id'] for r in filtered['restaurants']}
        restaurants = [r for r in restaurants if r['place_id'] in allowed]
        trace.append({'tool': 'search_restaurants', 'arguments': filtered['query'],
                      'result_count': len(restaurants), 'scope': 'mall_intersection'})
        if not restaurants:
            return _response(header + '\n\n有商场内食肆记录，但资料不足，无法确认符合指定菜系的店。', trace, [mall], mid)
        header += '\n菜系按互补来源筛选，食环署仅核实获准食肆及地址。'
    restaurants = restaurants[:requested_count(text, len(restaurants))]
    note = (f"按食环署名单的牌照及铺位记录，以下 {len(restaurants)} 家食肆获准带狗进入。"
            "名单可能不完整，其他宠物、犬只体型及座位限制请向分店确认。")
    return _response(f"{header}\n\n{note}\n\n{_listing(restaurants)}", trace, [mall, *restaurants], mid)


def _radius(text, default):
    match = RADIUS.search(text)
    if not match:
        return default
    raw = match[1].replace('两', '二')
    value = '零一二三四五六七八九十'.index(raw) if raw in '一二三四五六七八九十' else float(raw)
    return value / 1000 if match[2] in {'米', 'm', 'meter', 'meters', 'metre', 'metres'} else value


def station_answer(question):
    text = fold(question)
    if not (NEAR.search(text) or RADIUS.search(text)) or not DINING.search(text):
        return None
    if not re.search(r'沙田站|\bsha\s*tin\s+(?:mtr\s+)?station\b', text):
        if re.search(r'\bstation\b|[\u4e00-\u9fff]站(?:附近|周边|周围)', text):
            return _response('暂无该车站的可靠坐标。请在地图选择附近地点作为搜索中心。', [])
        return None
    station = LANDMARKS['sha_tin_station']
    radius = _radius(text, 1)
    if not 0 < radius <= 100:
        return _response('请提供大于 0 且不超过 100 公里的搜索范围。', [])
    allowed = None
    if cuisine := detect_cuisine_in_text(text):
        from pawplan.tools.search_restaurants import search_restaurants
        allowed = {r['place_id'] for r in search_restaurants('Sha Tin', cuisine=cuisine)['restaurants']}
    groups = {}
    for p in all_locations('restaurants', 'Sha Tin'):
        if allowed is not None and p['place_id'] not in allowed:
            continue
        location = p if p['latitude'] is not None else building_for(p)
        if not location:
            continue
        coords = (location['latitude'], location['longitude'])
        distance = distance_km((station['latitude'], station['longitude']), coords)
        if distance <= radius:
            key = 'distance_km' if location is p else 'building_distance_km'
            groups.setdefault(coords, []).append(dict(p, **{key: round(distance, 3)}))
    # Prefer different buildings before repeating a pin in the same complex.
    ordered = sorted(groups.values(), key=lambda group: group[0].get('distance_km', group[0].get('building_distance_km')))
    rows = [group[i] for i in range(max(map(len, ordered), default=0)) for group in ordered if i < len(group)]
    shown = rows[:requested_count(text, 5)]
    trace = [{'tool': 'station_restaurants', 'arguments': {'station': 'sha_tin_station', 'radius_km': radius,
              'cuisine': cuisine}, 'place_ids': [p['place_id'] for p in shown], 'result_count': len(shown)}]
    if not shown:
        return _response('沙田站指定范围内暂无符合条件且有可靠位置的食肆记录。', trace)
    return _response(f"在[沙田站]({station['source']})直线 {radius:g} 公里内，推荐以下 {len(shown)} 家获准带狗食肆。"
                     "优先展示不同建筑，建筑定位仅供参考，实际铺位请看楼层和地址。大型犬限制请向分店确认。"
                     + '\n\n' + _listing(shown), trace, shown)


def _nearby_answer(center, text, category, trace, question):
    mid = center['place_id']
    radius = _radius(question, 3)
    args = dict(center_id=mid, radius_km=radius, query=text, category=category,
                district=detect_district_in_text(text), limit=requested_count(question, 8))
    result = find_nearby(**args, center=center)
    trace.append({'tool': 'find_nearby', 'arguments': args, 'result_count': result['count'],
                  'retrieval': result.get('retrieval'), 'features': result.get('features', []),
                  'place_ids': [p['place_id'] for p in result['places']], 'error': result.get('error')})
    if result.get('error') == 'missing_center_coordinates':
        return _response(f"已选中 **{_name(center)}**，但缺少可靠的地点坐标，无法计算附近距离。"
                         '可在地图选择有坐标的地点，或取消选择后按地区查找。', trace, [center], mid)
    if result.get('error'):
        return _response('请核对地点类别，并提供大于 0 且不超过 100 公里的搜索范围。', trace, [center], mid)
    context = result['nearby']
    context['query'] = RADIUS.sub('', text).strip()
    label = NEARBY_LABELS.get(context['requested_type'] or category, '宠物相关地点')
    if result['features']:
        label += '（' + '、'.join(FEATURES[k] for k in result['features']) + '）'
    reply = f"以 **{_name(center)}** 为中心，搜索直线 {radius:g} 公里内的{label}。"
    if context['center_building']:
        reply += f"起点采用{context['center_building']}的建筑坐标。"
    reply += '距离按直线估算，实际步行或驾车距离会有所不同。'
    if context['alternative']:
        reply += '\n\n范围内没有可核实的专用狗公园记录。以下是可牵绳进入的**宠物共享公园**，请遵守指定范围。'
    if result['count']:
        reply += f"\n\n共找到 {result['total_count']} 个地点，按距离列出 {result['count']} 个。\n\n" + _listing(result['places'])
    else:
        reply += '\n\n这个范围内暂无符合条件且有可靠坐标的记录。可以扩大半径或换个类别。'
    if result['missing_coordinates']:
        reply += '\n\n缺少可靠坐标的记录未参与距离计算。'
    return {**_response(reply, trace, result['places'], mid), 'nearby': context}


def _service_answer(text, category, district=None):
    trace = []
    args = {'category': category, 'district': district, 'query': text}
    if not district:
        return _response('请告诉我所在地区，或从地图选择一个地点作为搜索中心。', trace)
    inferred, _ = semantic_intent(text)
    result = search_locations(text if inferred == category else '', category, district, limit=requested_count(text, 8),
                              semantic=inferred == category)
    trace.append({'tool': 'find_places', 'arguments': args, 'result_count': result['count'],
                  'retrieval': result.get('retrieval'), 'features': result.get('features', []),
                  'missing_coordinates': result.get('missing_coordinates', 0)})
    scope = district
    label = LABELS[category] if category else '宠物相关地点'
    if result.get('features'):
        label += '（' + '、'.join(FEATURES[k] for k in result['features']) + '）'
    if not result['count']:
        reply = f'在 {scope} 暂无可核实的{label}匹配记录。资料不足，无法判断实际是否存在。'
    else:
        reply = f"{scope} 有 {result['total_count']} 条{label}记录，列出 {result['count']} 条。\n\n{_listing(result['places'])}"
    if result.get('missing_coordinates'):
        reply += f"\n\n另有 {result['missing_coordinates']} 条记录缺少可靠坐标，未参与距离计算。"
    if category in {None, 'vets', 'groomers'}:
        reply += '\n\n以上为场地名录，具体服务及营业时间请向店家确认。'
    return _response(reply, trace, result['places'])


def _mentions(alias, text, key):
    name = name_key(alias)
    if name in {'宠物', '动物', '爱犬', '毛毛', '狗狗', 'pet', 'pets', 'cafe', 'mall', 'park', 'restaurant'}:
        return False
    if not name or name not in key:
        return False
    if name == key:
        return True
    if name.isascii():
        # Avoid matching e.g. "Bar" in "Barista" or "IFC" inside another word.
        return len(name) >= 3 and bool(re.search(r'(?<![a-z0-9])' + r'[^a-z0-9]*'.join(name) + r'(?![a-z0-9])', text))
    return len(name) >= 2


def named_place_answer(question: str):
    text = fold(question)
    key = name_key(text)
    if not key:
        return None
    matches = []
    for place in all_locations():
        if any(source.casefold() == text.strip() for source in place['source_ids']):
            return selected_place_answer(place['place_id'], question)
        for alias in place['aliases']:
            if _mentions(alias, text, key):
                matches.append((len(name_key(alias)), place, alias))
    if not matches:
        return None
    longest = max(score for score, _, _ in matches)
    best = [(p, alias) for score, p, alias in matches if score == longest]
    # A district that is part of the name (e.g. Central Market) is not a filter.
    remainder = text.replace(fold(best[0][1]), ' ')
    district = detect_district_in_text(remainder)
    category = _category(remainder)
    if any(p['category'] == 'malls' for p, _ in best) and (DINING.search(remainder) or detect_cuisine_in_text(remainder)):
        category = 'malls'
    places = list({p['place_id']: p for p, _ in best if (not district or p['district'] == district)
                   and (not category or p['category'] == category or NEAR.search(remainder))}.values())
    addressed = [p for p in places if p.get('address') and name_key(p['address']) in key]
    places = addressed or places
    trace = [{'tool': 'find_places', 'arguments': {'query': question, 'district': district, 'category': category},
              'result_count': len(places), 'place_ids': [p['place_id'] for p in places]}]
    if not places:
        return _response('找到了相似名称，但没有符合所给地区和类别的地点。请核对地区、名称或提供分店地址。', trace)
    if len(places) > 1:
        return _response(f'找到 {len(places)} 个同名或别名匹配地点，请按地址确认分店，或直接回复地点 ID。\n\n'
                         + _listing(places[:20]), trace, places[:20])
    return _location_answer(places[0], text, trace)


def directions_answer(question, selected_place_id=None):
    request = route_request(question)
    if request is None:
        return None
    origin, mode, remaining = request
    # A named destination may override a previous selection. Never use a named origin as the target.
    parts = re.split(r'怎么去|如何去|怎样去|前往|导航到|带我去|\bto\s+', fold(remaining), maxsplit=1)
    target = parts[-1].strip(' ，,。？?！!')
    deictic = re.search(r'这[里边家个间座处]|那[里边家个间座处]|该店|此处|\b(?:there|here|this|that|it)\b', target)
    explicit_target = len(parts) > 1 and target and not deictic
    if selected_place_id and not explicit_target:
        place = get_location(selected_place_id)
        if not place:
            return _response('所选地点已失效，请重新选择目的地。', [])
        trace = [{'tool': 'get_place', 'arguments': {'place_id': place['place_id']}, 'result_count': 1}]
    else:
        match = named_place_answer(target) if target and not deictic else None
        if not match or not match.get('selected_place_id'):
            if match and match['places']:
                return match
            return _response('请先在地图或推荐卡片中选择目的地，或告诉我具体的地点名称和分店地址。', [])
        place = match['places'][0]
        trace = match['tool_trace']
    route = destination_for(place, origin, mode)
    trace.append({'tool': 'get_directions', 'arguments': {'place_id': route.place_id, 'travel_mode': mode},
                  'precision': route.precision, 'result_count': int(bool(route.destination))})
    if not route.destination:
        return _response(f'**{_name(place)}** 缺少可用坐标和地址，无法可靠导航，请核对分店资料。',
                         trace, [place], route.place_id)
    start = '已填入你提供的起点，可在下方修改。' if origin else '可使用当前位置，或在下方输入起点。'
    reply = f"前往 **{_name(place)}**。{start}点击 **Get Directions** 在 Google 地图查看路线。"
    if mode == 'transit':
        reply += '\n\n' + route.notice
    return {**_response(reply, trace, [place], route.place_id), 'directions': route}


def nearby_followup(question, place_id, history):
    """Only reuse a nearby search from the last assistant turn at the same center."""
    if not history or not isinstance(history[-1], dict) or history[-1].get('role') != 'assistant':
        return question
    prev = history[-1].get('nearby')
    if not isinstance(prev, dict) or prev.get('center_id') != place_id or not prev.get('radius_km'):
        return question
    text = fold(question).strip()
    radius = RADIUS.search(text)
    if radius and not _category(text) and not semantic_intent(text)[0]:
        return f"附近{radius[0]} {prev.get('query') or '宠物友善设施'}"
    short = re.search(r'^(?:那|还有|what about|how about)|呢[?？]?$', text) and _category(text)
    if (short or NEAR.search(text)) and not radius:
        return f"附近{prev['radius_km']:g}公里 {text}" if short else f"{text} {prev['radius_km']:g}公里"
    return question


def selected_place_answer(place_id: str, question: str):
    result = get_place(place_id)
    trace = [{'tool': 'get_place', 'arguments': {'place_id': place_id}, 'result_count': result['count']}]
    if not result['place']:
        return _response('所选地点已不存在或资料不可用，请返回地图重新选择。', trace)
    return _location_answer(result['place'], fold(question), trace)


def _location_answer(p, text, trace):
    mid = p['place_id']
    if NEAR.search(text) or RADIUS.search(text):
        if re.search(r'宠物(?:友善|友好|相关)?设施|pet[- ]friendly facilities|pet services|宠物服务', text):
            return _nearby_answer(p, '', None, trace, text)
        # In “这家诊所附近有美容店吗” the first category describes the anchor.
        target = re.sub(r'^.*?(?:附近|周围|周边|邻近)', '', text)
        # In English, the requested service typically precedes "near this restaurant".
        target = re.split(r'\b(?:near|around|within)\b', target, maxsplit=1)[0].strip()
        if not target or not (_category(target) or semantic_intent(target)[0]):
            target = text
        category = _category(target) or semantic_intent(target)[0]
        if category:
            return _nearby_answer(p, target, category, trace, text)
        return _response('请说明要找附近的哪类地点，例如公园、餐厅或诊所。', trace, [p], mid)
    if p['category'] == 'malls' and (DINING.search(text) or detect_cuisine_in_text(text)
                                      or semantic_intent(text)[0] == 'restaurants'):
        return _mall_answer(p, trace, text)
    label = NEARBY_LABELS.get(p['place_type'], LABELS[p['category']])
    lines = [f"**{_name(p)}** · {label}", f"地点 ID {mid}",
             f"{p['district']} · {p.get('address') or '地址资料不足'}", _source(p)]
    if p.get('licence_no'):
        lines.append(f"牌照编号：{p['licence_no']}")
    if re.search('营业|开放|几点|opening|hours|open|close', text):
        hours = p.get('opening_hours') or p.get('opening_hours_json')
        lines.append(f'记录的开放时间为 {hours}' if hours and hours not in ('{}','[]','null') else '没有已核实的开放时间，请向场地确认。')
    if p['category'] == 'restaurants':
        lines.append('食环署名单记录该店获准带狗进入。大型犬、体型限制及具体座位安排资料不足，请向分店确认。')
    elif p['category'] == 'parks':
        data = p['facilities'] or {}
        info = data.get('ancillary_zh') or data.get('ancillary_en') if isinstance(data, dict) else None
        lines.append(info or '场内设施资料不足，请查阅场地来源。')
    else:
        rules = p['pet_rules']
        summary = rules.get('summary_zh') if isinstance(rules, dict) else None
        lines.append(summary or '宠物准入规则资料不足，请向场地核实。')
    building = building_for(p)
    if p['latitude'] is None and building:
        lines.append(f"地图标记为[{building['name']}]({building['source']})的建筑位置，具体铺位请按地址查找。")
    elif p['latitude'] is None:
        lines.append('缺少可靠的地点坐标，地图近似标记不能用于准确定位或距离计算。')
    return _response('\n\n'.join(lines), trace, [p], mid)


def activity_answer(question):
    """Route paraphrases that the legacy district and cuisine tools cannot express."""
    text = fold(question)
    if MALL.search(text) and DINING.search(text) and not NEAR.search(text):
        return _response('请在地图上选择具体商场，或提供商场全名，以便核对场内餐厅。', [])
    if re.search(r'中暑|如何预防|为什么|注意事项|急救|怎么治疗|怎么办|heatstroke', text):
        return None
    named = re.search(r'([a-z]+) (?:mall|plaza|clinic|restaurant)\b', text)
    if '不存在' in text or (named and named[1] not in {
            'a', 'any', 'friendly', 'shopping', 'vet', 'veterinary', 'the', 'best',
            'which', 'tin', 'shatin', 'chai', 'kong', 'kok', 'central', 'animal'}):
        return _response('未找到可确认的同名地点，请提供完整名称、分店地址或地点 ID。', [])
    if (NEAR.search(text) or RADIUS.search(text)) and (RADIUS.search(text)
            or re.search('这家|这间|这里|这个|该店|那家|this mall|this place', text)):
        return _response('请先在地图选择搜索中心，或给出具体地点名称，才能按距离查询。', [])
    if not _activity_query(text) and not detect_district_in_text(text):
        return None
    category, features = semantic_intent(text)
    if not features and detect_cuisine_in_text(text):
        return None
    if not features and (is_restaurant_query(text) or is_park_query(text) or complementary_place_type(text)) and not text.isascii():
        return None
    if category:
        return _service_answer(text, category, detect_district_in_text(text))
    return None
