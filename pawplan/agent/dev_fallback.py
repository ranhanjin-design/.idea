"""Rule-based path when DEEPSEEK_API_KEY is not set (midterm-half demo)."""

from __future__ import annotations

import json
import re

from pawplan.agent.intent import (
    classify_intent,
    complementary_place_type,
    is_park_query,
    is_restaurant_query,
)
from pawplan.agent.place_context import answer_selected_place, has_deictic_place_language
from pawplan.normalize import cuisine_label_zh, detect_cuisine_in_text
from pawplan.normalize import detect_district_in_text
from pawplan.tools.map_link import (
    PLACE_CATEGORY,
    district_explore_href,
    ids_explore_href,
    map_href_from_trace,
    shown_list_header,
)
from pawplan.tools.place_catalog import card_from_search_row, get_place
from pawplan.tools.place_name_search import search_places_by_name
from pawplan.tools.place_reason import decorate_place_cards
from pawplan.tools.park_hours import parse_requested_minutes
from pawplan.tools.search_knowledge import search_knowledge
from pawplan.tools.search_parks import search_parks
from pawplan.tools.search_places import search_places
from pawplan.tools.search_restaurants import search_restaurants

_FOLLOWUP_TOKENS = {
    "1",
    "1.",
    "一",
    "选项1",
    "選項1",
    "选1",
    "選1",
    "第一个",
    "第一個",
    "愿意",
    "願意",
    "改查",
    "列出",
    "列出来",
    "列出來",
}
_FOLLOWUP_DIGIT = re.compile(r"^[1１]$")
_RELAX_CUES = (
    "无法确认",
    "無法確認",
    "是否愿意",
    "是否願意",
    "改查获准",
    "改查獲准",
    "不限定菜系",
    "不限定",
    "只按可带狗进入",
)


def _is_followup(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    if raw.lower() in _FOLLOWUP_TOKENS:
        return True
    return bool(_FOLLOWUP_DIGIT.match(raw))


def _history_text(history: list | None) -> str:
    if not history:
        return ""
    parts: list[str] = []
    for item in history:
        if isinstance(item, dict):
            content = item.get("content") or ""
        else:
            content = getattr(item, "content", "") or ""
        text = str(content).strip()
        if text:
            parts.append(text)
    return "\n".join(parts)


def _history_offers_relax(history: list | None) -> bool:
    blob = _history_text(history)
    return any(cue in blob for cue in _RELAX_CUES)


def try_followup_from_history(
    user_question: str, history: list | None = None
) -> tuple[str, list[dict]] | None:
    """Deterministic follow-up: reply '1' after a cuisine miss -> permission-only search.

    Used by both DeepSeek and local-dev paths so short replies never depend on the model.
    """
    if not _is_followup(user_question):
        return None
    if not history:
        return None
    if not _history_offers_relax(history):
        return None
    district = detect_district_in_text(_history_text(history))
    if district:
        permission_q = f"{district}有没有获准让狗进入的食肆"
        return _answer_restaurants(permission_q, district)
    return (
        "可以帮你改查获准带狗进入的食肆。请告诉我地区（例如沙田、旺角）。",
        [],
    )


def _guess_unknown_district(text: str) -> str | None:
    """Use an explicit place phrase so unknown areas can return honest empty results."""
    raw = (text or "").strip()
    patterns = (
        r"^([\u4e00-\u9fffA-Za-z]{2,12})有没有",
        r"^([\u4e00-\u9fffA-Za-z]{2,12})有沒有",
        r"^([\u4e00-\u9fffA-Za-z ]{2,20})附近",
    )
    skip = {"附近", "哪里", "哪裡", "什么", "什麼", "哪些"}
    for pat in patterns:
        m = re.search(pat, raw)
        if not m:
            continue
        cand = m.group(1).strip()
        if cand and cand not in skip:
            return cand
    return None


def _park_type_from_text(text: str) -> str | None:
    lower = text.lower()
    if any(k in text or k in lower for k in ("共享", "inclusive")):
        return "inclusive_park"
    if any(
        k in text or k in lower
        for k in (
            "宠物公园",
            "寵物公園",
            "狗公园",
            "狗公園",
            "pet garden",
            "dog garden",
            "pet park",
            "dog park",
        )
    ):
        return "pet_garden"
    return None


def _answer_knowledge(user_question: str) -> tuple[str, list[dict]]:
    args = {"query": user_question, "limit": 3}
    result = search_knowledge(**args)
    trace = [
        {
            "tool": "search_knowledge",
            "arguments": args,
            "result_count": result["count"],
        }
    ]
    if result["count"] == 0:
        return (
            "我在当前知识库里没有找到足够依据来回答。你可以换个问法，例如："
            "「带狗散步怎样防中暑？」「公众泳滩可以带狗吗？」「获准食肆内要注意什么？」",
            trace,
        )

    lines = ["根据 PawPlan 知识库，相关说明如下：", ""]
    for i, doc in enumerate(result["documents"], 1):
        lines.append(f"{i}. **{doc['title_zh']}**")
        lines.append(doc.get("content_zh") or doc.get("summary_zh") or "")
        lines.append(
            f"来源：{doc.get('source_name')} — {doc.get('source_url')} "
            f"（核实日期 {doc.get('last_verified_at')}；置信度 {doc.get('confidence')}）"
        )
        lines.append("")
    lines.append("以上为资料摘要，出发前请再核对官方最新公告；健康问题请咨询兽医。")
    return "\n".join(lines), trace


def _answer_parks(user_question: str, district: str) -> tuple[str, list[dict]]:
    park_type = _park_type_from_text(user_question)
    require_latrine = any(
        k in user_question.lower() or k in user_question
        for k in ("狗厕", "狗廁", "latrine", "dog toilet")
    )
    open_minutes = parse_requested_minutes(user_question)
    hours_asked = any(
        k in user_question.lower() or k in user_question
        for k in ("开放", "開放", "几点", "幾點", "opening", "open at", "hours", "晚上", "pm")
    )
    args: dict = {
        "district": district,
        "limit": 5,
        "require_dog_latrine": require_latrine,
    }
    if park_type:
        args["park_type"] = park_type
    if open_minutes is not None and hours_asked:
        args["open_at"] = open_minutes
    result = search_parks(**args)
    shown = int(result["count"])
    total = int(result.get("total") or shown)
    trace = [
        {
            "tool": "search_parks",
            "arguments": args,
            "result_count": shown,
            "total": total,
        }
    ]
    if result["count"] == 0 and park_type and "open_at" not in args:
        relaxed = search_parks(district=district, limit=5)
        shown = int(relaxed["count"])
        total = int(relaxed.get("total") or shown)
        trace.append(
            {
                "tool": "search_parks",
                "arguments": {"district": district, "limit": 5},
                "result_count": shown,
                "total": total,
                "note": "relaxed_park_type",
            }
        )
        if relaxed["count"] == 0:
            return (f"数据库中暂无「{district}」的宠物公园/共享公园记录。", trace)
        result = relaxed
        if result.get("match_mode") == "nearby":
            header = (
                f"「{district}」没有直接对应的公园记录；附近有 {total} 个相关场地，先列出 {shown} 个："
                if total > shown
                else f"「{district}」没有直接对应的公园记录；以下是附近 {shown} 个相关场地："
            )
            trace[-1]["map_href"] = ids_explore_href(
                [f"park:{row['park_id']}" for row in result["parks"]]
            )
        else:
            header = shown_list_header(
                total=total,
                shown=shown,
                scope=f"未找到指定类型的完全匹配；{district}",
                unit="个",
                noun="相关场地",
                found_prefix=f"未找到指定类型的完全匹配；以下是 {district} 的",
            )
            if total <= shown:
                header = f"未找到指定类型的完全匹配；以下是 {district} 的 {shown} 个相关场地："
            trace[-1]["map_href"] = district_explore_href("parks", district)
    elif result["count"] == 0:
        if args.get("open_at") is not None:
            return (
                f"数据库里没有足够依据确认「{district}」在该时段开放的公园。"
                "开放时间无法解析或未收录的场地不会推荐。",
                trace,
            )
        return (f"数据库中暂无「{district}」的宠物公园/共享公园记录。", trace)
    else:
        label = district + (f"、{park_type}" if park_type else "")
        if result.get("match_mode") == "nearby":
            header = (
                f"「{district}」没有直接对应的公园记录；附近有 {total} 个场地，先列出最近 {shown} 个："
                if total > shown
                else f"「{district}」没有直接对应的公园记录；以下是附近 {shown} 个场地："
            )
            trace[0]["map_href"] = ids_explore_href(
                [row["place_id"] for row in result["parks"]]
            )
        else:
            header = shown_list_header(
                total=total,
                shown=shown,
                scope=f"「{label}」",
                unit="个",
                noun="场地",
                found_prefix=f"找到",
            )
            if total <= shown:
                header = f"找到 {shown} 个符合「{label}」的场地："
            if args.get("open_at") is not None or require_latrine:
                trace[0]["map_href"] = ids_explore_href(
                    [row["place_id"] for row in result["parks"]]
                )
            else:
                trace[0]["map_href"] = district_explore_href(
                    "parks",
                    district,
                    park_type if park_type in {"pet_garden", "inclusive_park"} else None,
                )

    type_label = {
        "pet_garden": "宠物公园",
        "inclusive_park": "宠物共享公园",
    }
    lines = [header, ""]
    for i, p in enumerate(result["parks"], 1):
        name = p["name_zh"] or p["name_en"] or p["park_id"]
        en = f"（{p['name_en']}）" if p.get("name_en") and p["name_en"] != name else ""
        kind = type_label.get(p["park_type"], p["park_type"])
        addr = p.get("address") or "地址见康文署资料"
        hours = p.get("opening_hours") or "开放时间未收录"
        lines.append(f"{i}. **{name}**{en} — {kind}")
        lines.append(f"   地区：{p.get('district') or district}")
        lines.append(f"   地址：{addr}")
        lines.append(f"   开放：{hours}")
        lines.append(
            f"   来源：[康文署官方场地资料]({p['source_url']})（核实日期 {p['last_verified_at']}）"
        )
    lines.append("")
    lines.append(
        "宠物公园通常有围栏；宠物共享公园一般须牵绳。"
        "资料来自康文署公开名单，出发前请再确认场规。"
    )
    return "\n".join(lines), trace


def _format_restaurant_block(restaurants: list[dict], district: str) -> list[str]:
    lines: list[str] = []
    for i, r in enumerate(restaurants, 1):
        name = r["name_zh"] or r["name_en"] or r["restaurant_id"]
        source = r["source_url"]
        lines.append(f"{i}. **{name}**")
        lines.append(f"   地区：{r.get('district') or district}")
        lines.append(f"   地址：{r['address']}")
        if r.get("licence_no"):
            lines.append(f"   牌照编号：{r['licence_no']}")
        label = r.get("cuisine_label_zh")
        if label:
            conf = r.get("cuisine_confidence")
            conf_txt = f"，置信度 {conf:.2f}" if isinstance(conf, (int, float)) else ""
            lines.append(f"   菜系标签：{label}{conf_txt}（非正式官方确认）")
        lines.append(
            f"   来源：[食环署本区获准食肆名单]({source})（核实日期 {r['last_verified_at']}）"
        )
    return lines


def _answer_restaurants(user_question: str, district: str) -> tuple[str, list[dict]]:
    cuisine = detect_cuisine_in_text(user_question)
    args: dict = {"district": district, "limit": 5}
    if cuisine:
        args["cuisine"] = cuisine
    result = search_restaurants(**args)
    trace = [
        {
            "tool": "search_restaurants",
            "arguments": args,
            "result_count": result["count"],
        }
    ]

    if cuisine:
        label = cuisine_label_zh(cuisine)
        if result.get("cuisine_confirmed") and result["count"] > 0:
            cuisine_total = int(result.get("total") or result["count"])
            cuisine_shown = int(result["count"])
            cuisine_header = (
                f"按菜系「{label}」筛选到 {cuisine_total} 间「{district}」获准带狗食肆，先列出 {cuisine_shown} 间。"
                if cuisine_total > cuisine_shown
                else f"按菜系「{label}」筛选到 {cuisine_shown} 间「{district}」获准带狗食肆。"
            )
            trace[0]["map_href"] = ids_explore_href(result.get("match_place_ids") or [])
            lines = [
                cuisine_header,
                "食环署公开名单**没有官方菜系字段**，以下仅按互补来源（OSM/人工核实）匹配，"
                "**非正式官方确认**，不能当作已核实的菜系推荐。",
                "",
            ]
            lines.extend(_format_restaurant_block(result["restaurants"], district))
            lines.append("")
            lines.append(
                f"若你更需要官方许可名单，是否愿意改查「{district}」获准带狗进入的食肆？"
                f"可以说「{district}有没有获准让狗进入的食肆」。"
            )
            return "\n".join(lines), trace

        permission_count = int(result.get("district_permission_count") or 0)
        if permission_count == 0:
            return (
                f"数据库中暂无「{district}」的获准带狗食肆，因此也无法确认是否有{label}。",
                trace,
            )
        return (
            f"食环署名单没有菜系字段，**无法确认**「{district}」是否有宠物友好的{label}。"
            f"我不会把其他不匹配的获准食肆当作{label}推荐。"
            f"是否愿意改查「{district}」获准带狗进入的食肆？"
            f"若愿意，请直接问「{district}有没有获准让狗进入的食肆」。",
            trace,
        )

    if result["count"] == 0:
        return (f"数据库中暂无「{district}」的匹配食肆。可以换一个地区再试。", trace)

    shown = int(result["count"])
    total = int(result.get("total") or shown)
    trace[0]["total"] = total
    if result.get("match_mode") == "nearby":
        trace[0]["map_href"] = ids_explore_href(
            [row["place_id"] for row in result["restaurants"]]
        )
        header = (
            f"「{district}」没有直接对应的食肆记录；附近有 {total} 间，先列出最近 {shown} 间。"
            if total > shown
            else f"「{district}」没有直接对应的食肆记录；以下是附近 {shown} 间："
        )
    else:
        trace[0]["map_href"] = district_explore_href("restaurants", district)
        header = (
            f"「{district}」有 {total} 间获准让狗只进入的食肆，先列出 {shown} 间。"
            if total > shown
            else f"找到 {shown} 间「{district}」获准让狗只进入的食肆："
        )
    lines = [
        header,
        "",
    ]
    lines.extend(_format_restaurant_block(result["restaurants"], district))
    lines.append("")
    lines.append(
        "名单来自食环署公开资料；出发前请再确认是否仍在最新名单及店内守则。"
    )
    return "\n".join(lines), trace


def _answer_complementary_places(
    user_question: str, district: str, place_type: str
) -> tuple[str, list[dict]]:
    result = search_places(district=district, place_type=place_type, limit=5)
    labels = {
        "mall": "宠物友善商场",
        "clinic": "宠物诊所/兽医",
        "vet": "宠物诊所/兽医",
        "groomer": "宠物美容",
    }
    label = labels.get(place_type, "相关地点")
    trace = [
        {
            "tool": "search_places",
            "arguments": {
                "district": district,
                "place_type": place_type,
                "limit": 5,
            },
            "result_count": result["count"],
            "total": int(result.get("total") or result["count"]),
        }
    ]
    if result["count"] == 0:
        return (
            f"目前数据库中暂无「{district}」的{label}记录。"
            "可以换一个地区，或改查获准带狗食肆 / 宠物公园。",
            trace,
        )
    shown = int(result["count"])
    total = int(result.get("total") or shown)
    if result.get("match_mode") == "nearby":
        trace[0]["map_href"] = ids_explore_href(
            [row.get("place_id") or "" for row in result["places"]]
        )
        header = (
            f"「{district}」没有直接对应的{label}；附近有 {total} 个，先列出最近 {shown} 个："
            if total > shown
            else f"「{district}」没有直接对应的{label}；以下是附近 {shown} 个："
        )
    else:
        trace[0]["map_href"] = district_explore_href(
            PLACE_CATEGORY.get(place_type, "malls"),
            district,
        )
        header = (
            f"「{district}」有 {total} 个{label}，先列出 {shown} 个。"
            if total > shown
            else f"找到 {shown} 个「{district}」{label}："
        )
    note = result.get("source_note") or "互补地点目录，非政府名单。"
    lines = [
        header,
        note,
        "",
    ]
    for i, p in enumerate(result["places"], 1):
        name = p.get("name_zh") or p.get("name_en") or "未命名"
        en = p.get("name_en")
        if en and en != name:
            name = f"{name} / {en}"
        addr = p.get("address") or "地址待补充"
        phone = p.get("phone") or ""
        url = p.get("source_url") or ""
        tier = p.get("evidence_tier")
        src = p.get("source_name") or ""
        lines.append(f"{i}. {name}")
        lines.append(f"   类型：{p.get('place_type')}｜地址：{addr}")
        if phone:
            lines.append(f"   电话：{phone}")
        if src:
            tier_label = f"｜证据层级 Tier {tier}" if tier else ""
            lines.append(f"   来源类型：{src}{tier_label}")
        if url:
            label = {"AFCD": "渔护署兽医诊所名单", "mall_official": "商场官网宠物政策", "venue_official": "场地自有网页"}.get(src, "第三方场地详情")
            lines.append(f"   来源：[{label}]({url})")
        detail = p.get("source_detail_url")
        if detail and detail != url:
            lines.append(f"   场地详情：[查看对应场地]({detail})")
        if p.get("source_note"):
            lines.append(f"   资料说明：{p['source_note']}")
        policy = p.get("pet_policy_json") or ""
        if policy and "summary_zh" in policy:
            try:
                summary = json.loads(policy).get("summary_zh")
                if summary:
                    lines.append(f"   准入摘要：{summary}")
            except Exception:
                pass
        lines.append(f"   核实日期：{p.get('last_verified_at')}")
        lines.append("")
    lines.append("到访或预约前，请向对应场地确认最新服务、开放时间及宠物规则。")
    return "\n".join(lines), trace


def _answer_place(user_question: str) -> tuple[str, list[dict]]:
    district = detect_district_in_text(user_question) or _guess_unknown_district(
        user_question
    )
    park = is_park_query(user_question)
    restaurant = is_restaurant_query(user_question)
    complementary = complementary_place_type(user_question)
    cuisine = detect_cuisine_in_text(user_question)

    if not district:
        if cuisine:
            return (
                "可以帮你查宠物友好餐厅。请告诉我地区（例如沙田、旺角），并说明菜系。",
                [],
            )
        if complementary:
            return (
                f"可以帮你查{complementary}相关地点。请告诉我地区（例如沙田、湾仔）。",
                [],
            )
        if park and not restaurant:
            return (
                "可以帮你查康文署宠物公园/宠物共享公园。请告诉我地区（例如沙田、湾仔）。",
                [],
            )
        return (
            "可以帮你查获准带狗食肆、宠物公园、宠物友善商场或诊所。"
            "请告诉我地区（例如沙田、旺角），并说明地点类型。",
            [],
        )

    if complementary and not park and not restaurant:
        return _answer_complementary_places(user_question, district, complementary)
    if park and not restaurant:
        return _answer_parks(user_question, district)
    if restaurant and not park:
        return _answer_restaurants(user_question, district)
    if park and restaurant:
        return _answer_parks(user_question, district)

    if complementary:
        return _answer_complementary_places(user_question, district, complementary)

    park_reply, park_trace = _answer_parks(user_question, district)
    if park_trace and park_trace[0].get("result_count", 0) > 0:
        return park_reply, park_trace
    return _answer_restaurants(user_question, district)


def _cards_from_trace(trace: list[dict]) -> list[dict]:
    cards: list[dict] = []
    for item in trace or []:
        tool = item.get("tool")
        args = item.get("arguments") or {}
        if tool == "search_restaurants":
            result = search_restaurants(
                args.get("district"),
                limit=int(args.get("limit") or 5),
                cuisine=args.get("cuisine"),
            )
            cards.extend(card_from_search_row(row, "restaurants") for row in result.get("restaurants") or [])
        elif tool == "search_parks":
            result = search_parks(
                args.get("district"),
                park_type=args.get("park_type"),
                require_dog_latrine=bool(args.get("require_dog_latrine")),
                limit=int(args.get("limit") or 5),
                open_at=args.get("open_at"),
            )
            cards.extend(card_from_search_row(row, "parks") for row in result.get("parks") or [])
        elif tool == "search_places":
            result = search_places(
                args.get("district"),
                place_type=args.get("place_type"),
                limit=int(args.get("limit") or 5),
            )
            cards.extend(card_from_search_row(row, "places") for row in result.get("places") or [])
    # Keep first occurrence of each place_id.
    uniq = []
    seen = set()
    for card in cards:
        pid = card.get("place_id")
        if not pid or pid in seen:
            continue
        seen.add(pid)
        uniq.append(card)
    return uniq


def _answer_by_place_name(user_question: str) -> dict | None:
    if detect_district_in_text(user_question):
        return None
    result = search_places_by_name(user_question)
    trace = [{
        "tool": "search_places_by_name",
        "arguments": {"query": user_question},
        "result_count": result.get("count", 0),
    }]
    if result.get("match") == "unique":
        place = result["places"][0]
        contextual = answer_selected_place(user_question, place["place_id"])
        if contextual is not None:
            reply, selected_trace, places = contextual
            return {
                "reply": reply,
                "tool_trace": trace + selected_trace,
                "places": places,
                "selected_place": places[0] if places else place,
                "map_mode": "nearby" if any(item.get("tool") == "search_nearby" for item in selected_trace) else "results",
            }
        card = get_place(place["place_id"]) or place
        reply = (
            f"找到地点 **{card.get('name')}**。\n"
            f"地区：{card.get('district')}\n"
            f"地址：{card.get('address') or '未收录'}\n"
            f"来源：{card.get('source_url')}（核实日期 {card.get('last_verified_at')}）"
        )
        return {
            "reply": reply,
            "tool_trace": trace,
            "places": [card],
            "selected_place": card,
            "map_mode": "results",
        }
    if result.get("match") == "multiple":
        lines = [
            f"找到 {result['count']} 个同名或相近名称的地点，请根据地区和地址区分：",
            "",
        ]
        for i, card in enumerate(result["places"], 1):
            lines.append(f"{i}. **{card.get('name')}**")
            lines.append(f"   地区：{card.get('district') or '未收录'}")
            lines.append(f"   地址：{card.get('address') or '未收录'}")
        lines.append("")
        lines.append("请告诉我是哪一间，或在地图上选择后再问。")
        return {
            "reply": "\n".join(lines),
            "tool_trace": trace,
            "places": result["places"],
            "selected_place": None,
            "map_mode": "results",
        }
    return None


def run_dev_answer(
    user_question: str,
    history: list | None = None,
    place_id: str | None = None,
) -> dict:
    followed = try_followup_from_history(user_question, history)
    if followed is not None:
        reply, trace = followed
        return {
            "reply": reply,
            "tool_trace": trace,
            "places": decorate_place_cards(_cards_from_trace(trace)),
            "selected_place": None,
            "map_mode": "results",
        }

    selected = (place_id or "").strip() or None
    if selected:
        contextual = answer_selected_place(user_question, selected)
        if contextual is not None:
            reply, trace, places = contextual
            return {
                "reply": reply,
                "tool_trace": trace,
                "places": decorate_place_cards(places),
                "selected_place": decorate_place_cards(places)[0] if places else None,
                "map_mode": "nearby" if any(item.get("tool") == "search_nearby" for item in trace) else "results",
            }

    if has_deictic_place_language(user_question) and not selected:
        named = _answer_by_place_name(user_question)
        if named is not None:
            named["places"] = decorate_place_cards(named.get("places"))
            if named.get("selected_place"):
                named["selected_place"] = decorate_place_cards([named["selected_place"]])[0]
            return named
        return {
            "reply": "请先在地图上选择一个地点，或告诉我具体店名/地区。选中后我可以直接回答“这家”或“附近”的问题。",
            "tool_trace": [],
            "places": [],
            "selected_place": None,
            "map_mode": "results",
        }

    if not selected:
        named = _answer_by_place_name(user_question)
        if named is not None:
            named["places"] = decorate_place_cards(named.get("places"))
            if named.get("selected_place"):
                named["selected_place"] = decorate_place_cards([named["selected_place"]])[0]
            return named

    intent = classify_intent(user_question)

    if intent == "out_of_scope":
        return {
            "reply": (
                "这个问题超出了 PawPlan 目前的范围。"
                "我可以回答香港宠物友善相关的护理/规则问题，或查询宠物公园、获准带狗食肆、"
                "宠物友善商场与诊所。例如：「带狗散步怎样防中暑？」或「沙田有没有宠物公园？」"
            ),
            "tool_trace": [],
            "places": [],
            "selected_place": None,
            "map_mode": "results",
        }

    if intent == "place":
        reply, trace = _answer_place(user_question)
    else:
        reply, trace = _answer_knowledge(user_question)
    places = decorate_place_cards(_cards_from_trace(trace))
    return {
        "reply": reply,
        "tool_trace": trace,
        "places": places,
        "selected_place": None,
        "map_mode": "results",
        "map_href": map_href_from_trace(trace, places, "results"),
    }


def run_dev_fallback(
    user_question: str,
    history: list | None = None,
    place_id: str | None = None,
) -> tuple[str, list[dict]]:
    result = run_dev_answer(user_question, history=history, place_id=place_id)
    return result["reply"], result["tool_trace"]
