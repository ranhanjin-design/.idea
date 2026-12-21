"""Selected-place follow-ups for Map → Agent context."""

from __future__ import annotations

import re

from pawplan.agent.intent import any_hint, hint_in_text
from pawplan.normalize import detect_district_in_text
from pawplan.tools.navigation import get_directions
from pawplan.tools.nearby import normalize_nearby_category, search_nearby
from pawplan.tools.place_catalog import get_place, parse_json_field
from pawplan.tools.search_knowledge import search_knowledge

DEICTIC_PHRASES = (
    "这家",
    "這家",
    "这间",
    "這間",
    "这里",
    "這裡",
    "这个地方",
    "這個地方",
    "该店",
    "該店",
    "此地",
    "this place",
    "this restaurant",
    "this park",
    "near here",
    "around here",
)
DEICTIC_EN_WORDS = ("here",)

NEARBY_HINTS = ("附近", "周边", "周邊", "nearby", "near here", "around here", " near ")
DIRECTION_HINTS = (
    "怎么去",
    "怎麼去",
    "如何去",
    "导航",
    "導航",
    "路线",
    "路線",
    "directions",
    "how can i get",
    "how do i get",
    "get there",
)
LARGE_DOG_HINTS = ("大型犬", "大型狗", "large dog", "big dog")
RULE_HINTS = ("规则", "規則", "守则", "守則", "规定", "規定", "rules")
HOUR_HINTS = (
    "营业",
    "營業",
    "开放",
    "開放",
    "几点",
    "幾點",
    "opening hours",
    "opening time",
    "what time",
    "open at",
)
SEARCH_HINTS = (
    "有没有",
    "有沒有",
    "找",
    "推荐",
    "is there",
    "are there",
    "which",
    "find",
    "where can",
)


def has_deictic_place_language(text: str) -> bool:
    raw = text or ""
    if any_hint(raw, DEICTIC_PHRASES):
        return True
    return any(hint_in_text(raw, word) for word in DEICTIC_EN_WORDS)


def has_selected_place_language(text: str) -> bool:
    return (
        has_deictic_place_language(text)
        or any_hint(text, NEARBY_HINTS)
        or any_hint(text, DIRECTION_HINTS)
    )


def looks_like_new_place_search(text: str) -> bool:
    raw = text or ""
    if detect_district_in_text(raw):
        return True
    return any_hint(raw, SEARCH_HINTS)


def nearby_category_from_text(text: str) -> str | None:
    if any_hint(
        text,
        (
            "狗公园",
            "狗公園",
            "宠物公园",
            "寵物公園",
            "公园",
            "公園",
            "pet park",
            "dog park",
            "pet garden",
            "dog garden",
            "park",
            "parks",
        ),
    ):
        return "parks"
    if any_hint(text, ("诊所", "診所", "兽医", "獸醫", "vet", "clinic")):
        return "vets"
    if any_hint(text, ("美容", "groomer", "grooming")):
        return "groomers"
    if any_hint(text, ("商场", "商場", "mall")):
        return "malls"
    if any_hint(text, ("餐厅", "餐廳", "食肆", "restaurant")):
        return "restaurants"
    return None


def nearby_park_type_from_text(text: str) -> str | None:
    if any_hint(text, ("共享", "inclusive")):
        return "inclusive_park"
    if any_hint(
        text,
        (
            "狗公园",
            "狗公園",
            "宠物公园",
            "寵物公園",
            "pet park",
            "dog park",
            "pet garden",
            "dog garden",
        ),
    ):
        return "pet_garden"
    return None


def wants_dog_latrine(text: str) -> bool:
    return any_hint(text, ("狗厕", "狗廁", "latrine", "dog toilet"))


def extract_origin(text: str) -> str | None:
    raw = (text or "").strip()
    patterns = (
        r"从(.{2,20}?)出发",
        r"從(.{2,20}?)出發",
        r"from ([A-Za-z0-9 \-]{2,40})",
    )
    for pat in patterns:
        match = re.search(pat, raw, flags=re.IGNORECASE)
        if match:
            return match.group(1).strip(" ，,")
    return None


def _hours_text(place: dict) -> str:
    hours = place.get("opening_hours")
    if hours:
        return str(hours)
    return "开放/营业时间尚未核实"


def _facility_bits(item: dict) -> str:
    facilities = parse_json_field(item.get("facilities_json"))
    bits = []
    if facilities.get("has_dog_latrine") in (True, "true", 1, "1"):
        bits.append("有狗厕")
    elif item.get("category") == "parks":
        bits.append("狗厕未确认")
    zh = facilities.get("facilities_zh") or facilities.get("ancillary_zh")
    if zh:
        bits.append(str(zh))
    return "｜".join(bits)


def answer_selected_place(question: str, place_id: str) -> tuple[str, list[dict], list[dict]] | None:
    place = get_place(place_id)
    if not place:
        return (
            f"没有找到地点 {place_id}。请回到地图重新选择一个地点。",
            [],
            [],
        )

    raw = question or ""
    name = place["name"]
    cards = [place]
    deictic = has_deictic_place_language(raw)
    new_search = looks_like_new_place_search(raw)

    if any_hint(raw, DIRECTION_HINTS):
        origin = extract_origin(raw)
        result = get_directions(place["place_id"], origin=origin)
        trace = [{"tool": "get_directions", "arguments": {"place_id": place["place_id"], "origin": origin}, "result_count": 1 if result.get("ok") else 0}]
        if not result.get("ok"):
            return (result.get("message") or "无法生成导航。", trace, cards)
        origin_txt = f"从 {origin} 出发，" if origin else "如未指定起点，可在地图里用当前位置或手动输入起点。"
        reply = (
            f"目的地是 **{name}**（{place.get('address') or place.get('district')}）。\n"
            f"{origin_txt}\n"
            f"导航链接：{result['directions_url']}\n"
            f"{result['note']}"
        )
        cards[0] = {**place, "directions_url": result["directions_url"]}
        return reply, trace, cards

    if any_hint(raw, NEARBY_HINTS):
        if detect_district_in_text(raw) and not deictic:
            return None
        category = nearby_category_from_text(raw) or "parks"
        park_type = nearby_park_type_from_text(raw) if category == "parks" else None
        require_latrine = wants_dog_latrine(raw)
        radius = 5.0 if place.get("precision") == "district_centroid" else 3.0
        result = search_nearby(
            place["place_id"],
            category,
            radius_km=radius,
            limit=5,
            park_type=park_type,
            require_dog_latrine=require_latrine,
        )
        used_radius = result.get("used_radius_km")
        expanded_from = result.get("expanded_from_km")
        trace = [{
            "tool": "search_nearby",
            "arguments": {
                "place_id": place["place_id"],
                "category": category,
                "radius_km": radius,
                "used_radius_km": used_radius,
                "expanded_from_km": expanded_from,
                "park_type": park_type,
                "require_dog_latrine": require_latrine,
            },
            "result_count": result.get("count", 0),
            "total": result.get("total", result.get("count", 0)),
        }]
        if park_type == "pet_garden":
            label = "宠物公园"
        elif park_type == "inclusive_park":
            label = "宠物共享公园"
        else:
            label = {
                "parks": "公园",
                "restaurants": "获准食肆",
                "vets": "兽医诊所",
                "groomers": "宠物美容",
                "malls": "宠物友善商场",
            }.get(normalize_nearby_category(category) or "", "相关地点")
        if result.get("error") == "missing_coordinates":
            return (f"**{name}** 缺少坐标，暂时不能按附近距离搜索。", trace, cards)
        approximate = result.get("distance_type") != "straight_line"
        inclusive_parks = result.get("inclusive_parks") or []
        nearest_fallback = result.get("nearest_fallback")
        extra = "并带狗厕" if require_latrine else ""

        def _append_place_lines(lines: list[str], items: list[dict], start: int = 1) -> None:
            for i, item in enumerate(items, start):
                dist = item.get("distance_km")
                dist_txt = f" — {dist} km" if dist is not None else ""
                lines.append(f"{i}. **{item['name']}**{dist_txt}")
                lines.append(f"   类别：{item.get('place_type')}｜地区：{item.get('district')}")
                lines.append(f"   地址：{item.get('address') or '未收录'}")
                if item.get("precision") == "suspicious" or item.get("coord_note"):
                    lines.append("   坐标待核实")
                facilities = _facility_bits(item)
                if facilities:
                    lines.append(f"   设施：{facilities}")
                lines.append(
                    f"   来源：{item.get('source_url')}（核实日期 {item.get('last_verified_at')}）"
                )

        nearby_cards = [place]
        if result["count"] == 0:
            lines = []
            if approximate:
                lines.append(
                    f"以 **{name}** 为中心，同一地区没有找到{label}{extra}。"
                    "可以换一个类别，或改查同一地区的名单。"
                )
            else:
                final_radius = used_radius if used_radius is not None else radius
                if expanded_from is not None:
                    lines.append(
                        f"{expanded_from:g} 公里内没有找到{label}{extra}，已放宽到 {final_radius:g} 公里，仍没有找到。"
                    )
                else:
                    lines.append(
                        f"以 **{name}** 为中心，{final_radius:g} 公里内没有找到{label}{extra}。"
                    )
                lines.append("以下距离为直线距离，不是步行或驾车路程。")
                if nearest_fallback:
                    lines.append(
                        f"最近的宠物公园是 **{nearest_fallback['name']}**，"
                        f"直线距离 {nearest_fallback['distance_km']} km。"
                    )
                    nearby_cards.append(nearest_fallback)
                else:
                    lines.append("可以换一个类别，或改查同一地区的名单。")
            if inclusive_parks:
                inclusive_shown = len(inclusive_parks)
                inclusive_total = int(result.get("inclusive_total") or inclusive_shown)
                lines.append("")
                lines.append(
                    (
                        f"3 公里内有 {inclusive_total} 个宠物共享公园，先列出最近 {inclusive_shown} 个。"
                        "这些不是宠物公园；一般须牵绳，部分只开放指定位置："
                        if inclusive_total > inclusive_shown
                        else "以下为 3 公里内的宠物共享公园，不是宠物公园；一般须牵绳，部分只开放指定位置："
                    )
                )
                lines.append("")
                _append_place_lines(lines, inclusive_parks)
                nearby_cards.extend(inclusive_parks)
            return "\n".join(lines), trace, nearby_cards

        shown = int(result.get("count") or 0)
        nearby_total = int(result.get("total") or shown)
        if approximate:
            lines = [
                f"当前地点 **{name}** 的坐标是分区近似位置，不能给出精确直线距离。",
                (
                    f"同一地区有 {nearby_total} 个可核对的{label}{extra}，先列出 {shown} 个："
                    if nearby_total > shown
                    else f"以下是同一地区可核对的 {shown} 个{label}："
                ),
                "",
            ]
        elif expanded_from is not None:
            lines = [
                (
                    f"{expanded_from:g} 公里内没有找到{label}{extra}，已放宽到 {used_radius:g} 公里，"
                    f"附近有 {nearby_total} 个，先列出最近 {shown} 个。"
                    if nearby_total > shown
                    else f"{expanded_from:g} 公里内没有找到{label}{extra}，已放宽到 {used_radius:g} 公里。"
                ),
                "以下距离为直线距离，不是步行或驾车路程。",
                "",
            ]
        else:
            show_radius = used_radius if used_radius is not None else radius
            lines = [
                (
                    f"以 **{name}** 为中心，{show_radius:g} 公里内有 {nearby_total} 个{label}{extra}，先列出最近 {shown} 个："
                    if nearby_total > shown
                    else f"以 **{name}** 为中心，{show_radius:g} 公里内找到 {shown} 个{label}："
                ),
                "以下距离为直线距离，不是步行或驾车路程。",
                "",
            ]
        _append_place_lines(lines, result["places"])
        nearby_cards.extend(result["places"])
        if inclusive_parks:
            inclusive_shown = len(inclusive_parks)
            inclusive_total = int(result.get("inclusive_total") or inclusive_shown)
            lines.append("")
            lines.append(
                (
                    f"3 公里内有 {inclusive_total} 个宠物共享公园，先列出最近 {inclusive_shown} 个。"
                    "这些不是宠物公园；一般须牵绳，部分只开放指定位置："
                    if inclusive_total > inclusive_shown
                    else "以下为 3 公里内的宠物共享公园，不是宠物公园；一般须牵绳，部分只开放指定位置："
                )
            )
            lines.append("")
            _append_place_lines(lines, inclusive_parks)
            nearby_cards.extend(inclusive_parks)
        if approximate:
            lines.append("")
            lines.append("请在地图上核对这些地点，不要把分区近似坐标当成精确路程。")
        return "\n".join(lines), trace, nearby_cards

    if place.get("category") == "malls" and any(
        k in raw or k in raw.lower() for k in ("餐厅", "餐廳", "食肆", "restaurant")
    ):
        trace = [{
            "tool": "get_place",
            "arguments": {"place_id": place["place_id"]},
            "result_count": 1,
        }]
        reply = (
            f"当前地点是商场 **{name}**（{place.get('district')}）。\n"
            "目前没有可靠的商场内部餐厅关联资料，资料不足，不能根据商场名称推断里面有哪些宠物友善餐厅。"
            "如果你想找附近获准带狗食肆，可以继续问「这间商场附近有没有宠物友善餐厅」。"
        )
        return reply, trace, cards

    hours_asked = any_hint(raw, HOUR_HINTS)
    if hours_asked and new_search and not deictic:
        return None

    if (
        any_hint(raw, LARGE_DOG_HINTS + RULE_HINTS)
        or hours_asked
        or has_selected_place_language(raw)
    ):
        trace = [{
            "tool": "get_place",
            "arguments": {"place_id": place["place_id"]},
            "result_count": 1,
        }]
        lines = [
            f"当前地点：**{name}**",
            f"类别：{place.get('place_type')}｜地区：{place.get('district')}",
            f"地址：{place.get('address') or '未收录'}",
            f"时间：{_hours_text(place)}",
            f"来源：{place.get('source_url')}（核实日期 {place.get('last_verified_at')}）",
            "",
        ]
        if place.get("category") == "restaurants":
            permitted = "是" if place.get("dog_permission") in (1, True, "1") else "未在获准名单中确认"
            lines.append(f"食环署获准让狗进入：{permitted}。")
            if any_hint(raw, LARGE_DOG_HINTS):
                lines.append(
                    "官方获准名单没有大型犬专项字段，现有资料不足以确认这间餐厅是否允许大型犬进入。"
                    "请向餐厅核实体型、座位和店内守则，我不会自行推断。"
                )
            else:
                knowledge = search_knowledge("进入获准食肆后需要遵守哪些规则？", 2)
                trace.append({
                    "tool": "search_knowledge",
                    "arguments": {"query": "进入获准食肆后需要遵守哪些规则？", "limit": 2},
                    "result_count": knowledge.get("count", 0),
                })
                if knowledge.get("documents"):
                    doc = knowledge["documents"][0]
                    lines.append(doc.get("content_zh") or "")
                    lines.append(
                        f"规则来源：{doc.get('source_url')}（核实日期 {doc.get('last_verified_at')}）"
                    )
        elif place.get("category") == "malls":
            policy = parse_json_field(place.get("pet_policy_json"))
            if policy:
                lines.append(f"商场宠物规则摘要：{policy}")
            else:
                lines.append("目前没有足够的商场内部宠物规则，不能推断大型犬或推车要求。")
        elif place.get("category") == "parks":
            lines.append("宠物公园与共享公园规则不同；共享公园通常需要牵绳。出发前请再核对场规。")
            if any_hint(raw, LARGE_DOG_HINTS):
                lines.append("现有公园资料没有单独的大型犬禁入字段，不能据此保证或否定大型犬进入。")
        else:
            lines.append("该地点的宠物规则以场地最新公布为准；资料不足时不能自行推断。")
        if place.get("precision") == "district_centroid":
            lines.append("地图位置目前是分区近似坐标。")
        return "\n".join(lines), trace, cards

    return None
