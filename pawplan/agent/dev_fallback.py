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
from pawplan.normalize import cuisine_label_zh, detect_cuisine_in_text, detect_district_in_text
from pawplan.tools.search_knowledge import search_knowledge
from pawplan.agent.catalog import navigation, page, summary
from pawplan.tools.search_places import search_places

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
    "好",
    "好的",
    "是",
    "要",
    "改查",
    "列出",
    "列出来",
    "列出來",
    "ok",
    "yes",
}
_FOLLOWUP_DIGIT = re.compile(r"^[1１]$")
_RELAX_CUES = (
    "无法确认",
    "無法確認",
    "改查",
    "获准",
    "獲准",
    "愿意",
    "願意",
    "不限定",
    "茶餐厅",
    "茶餐廳",
    "菜系",
    "点心",
    "咖啡",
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
    target = navigation(user_question, history)
    if target:
        pos, start, size = target
        if start < 0:
            return "序号从 1 开始，请输入正整数。", []
        result, event = page(pos.tool, pos.arguments(), start, size)
        if not result["count"]:
            return f"「{pos.district}」当前筛选共 {result['total_count']} 条，没有第 {start+1} 条。", [event]
        header = summary(result)
        if pos.tool == "search_parks":
            return _format_parks(result, pos.district, header), [event]
        lines = _format_restaurant_block(result["restaurants"], pos.district, start)
        return "\n".join([header, "", *lines]), [event]
    if not _is_followup(user_question):
        return None
    if not history:
        return None
    if not _history_offers_relax(history):
        return None
    last = history[-1].get("position") if isinstance(history[-1], dict) else None
    district = last["district"] if last else detect_district_in_text(_history_text(history))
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
        for k in ("专用", "專用", "狗公园", "狗公園", "pet garden", "dog garden")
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
    args: dict = {
        "district": district,
        "require_dog_latrine": require_latrine,
    }
    if park_type:
        args["park_type"] = park_type
    result, event = page("search_parks", args, question=user_question)
    trace = [event]
    if result["count"] == 0 and park_type:
        relaxed, event = page("search_parks", {"district": district, "require_dog_latrine": require_latrine})
        trace.append({**event, "note": "relaxed_park_type"})
        if relaxed["count"] == 0:
            return (f"数据库中暂无「{district}」的宠物公园/共享公园记录。", trace)
        result = relaxed
        header = "未找到指定类型的完全匹配，放宽类型后" + summary(result)
    elif result["count"] == 0:
        return (f"数据库中暂无「{district}」的宠物公园/共享公园记录。", trace)
    else:
        header = summary(result)
    return _format_parks(result, district, header), trace


def _format_parks(result, district, header):
    type_label = {
        "pet_garden": "宠物公园",
        "inclusive_park": "宠物共享公园",
    }
    lines = [header, ""]
    for i, p in enumerate(result["parks"], result["offset"] + 1):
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
    return "\n".join(lines)


def _format_restaurant_block(restaurants: list[dict], district: str, offset=0) -> list[str]:
    lines: list[str] = []
    for i, r in enumerate(restaurants, offset + 1):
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
    args: dict = {"district": district}
    if cuisine:
        args["cuisine"] = cuisine
    result, event = page("search_restaurants", args, question=user_question)
    trace = [event]

    if cuisine:
        label = cuisine_label_zh(cuisine)
        if result.get("cuisine_confirmed") and result["count"] > 0:
            lines = [
                f"按菜系「{label}」筛选「{district}」获准带狗食肆，" + summary(result),
                "食环署公开名单**没有官方菜系字段**，以下仅按互补来源（OSM/人工核实）匹配，"
                "**非正式官方确认**，不能当作已核实的菜系推荐。",
                "",
            ]
            lines.extend(_format_restaurant_block(result["restaurants"], district, result["offset"]))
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

    lines = [
        f"「{district}」获准让狗只进入的食肆" + summary(result),
        "",
    ]
    lines.extend(_format_restaurant_block(result["restaurants"], district, result["offset"]))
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
        }
    ]
    if result["count"] == 0:
        return (
            f"目前数据库中暂无「{district}」的{label}记录。"
            "可以换一个地区，或改查获准带狗食肆 / 宠物公园。",
            trace,
        )
    note = result.get("source_note") or "互补地点目录，非政府名单。"
    lines = [
        f"找到 {result['count']} 个「{district}」{label}：",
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

    if not district:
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


def run_dev_fallback(user_question: str, history: list | None = None) -> tuple[str, list[dict]]:
    followed = try_followup_from_history(user_question, history)
    if followed is not None:
        return followed

    intent = classify_intent(user_question)

    if intent == "out_of_scope":
        return (
            "这个问题超出了 PawPlan 目前的范围。"
            "我可以回答香港宠物友善相关的护理/规则问题，或查询宠物公园、获准带狗食肆、"
            "宠物友善商场与诊所。例如：「带狗散步怎样防中暑？」或「沙田有没有宠物公园？」",
            [],
        )

    if intent == "place":
        return _answer_place(user_question)

    return _answer_knowledge(user_question)
