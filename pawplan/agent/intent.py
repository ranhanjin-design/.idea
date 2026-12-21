"""Intent routing for midterm-half agent (knowledge first)."""

from __future__ import annotations

import re

from pawplan.normalize import detect_cuisine_in_text, detect_district_in_text

OUT_OF_SCOPE_HINTS = (
    "股票",
    "股巿",
    "股市",
    "作业",
    "功课",
    "作业答案",
    "新闻",
    "stock",
    "homework",
    "crypto",
    "比特币",
    "写代码作业",
    "drop table",
    "删库",
)

KNOWLEDGE_HINTS = (
    "中暑",
    "热射病",
    "散步",
    "喝水",
    "补水",
    "牵绳",
    "清理",
    "泳滩",
    "海滩",
    "沙滩",
    "beach",
    "规则",
    "守则",
    "可不可以",
    "可以带狗",
    "能否",
    "怎么",
    "如何",
    "为什么",
    "heatstroke",
    "轻铁",
    "政策",
    "负责任",
    "注意事项",
)

PARK_HINTS = (
    "公园",
    "公園",
    "宠物公园",
    "寵物公園",
    "狗公园",
    "狗公園",
    "共享公园",
    "共享公園",
    "pet garden",
    "dog garden",
    "pet park",
    "dog park",
    "inclusive park",
    "park",
    "parks",
    "狗厕",
    "狗廁",
    "dog latrine",
)

RESTAURANT_HINTS = (
    "餐厅",
    "餐廳",
    "食肆",
    "饭店",
    "飯店",
    "食物店",
    "食店",
    "咖啡馆",
    "咖啡店",
    "restaurant",
    "cafe",
    "点心",
    "饮茶",
    "飲茶",
    "茶楼",
    "茶樓",
    "法餐",
    "日料",
    "粤菜",
    "粵菜",
    "西餐",
)

MALL_HINTS = (
    "商场",
    "商場",
    "购物中心",
    "購物中心",
    "mall",
    "shopping mall",
)

CLINIC_HINTS = (
    "诊所",
    "診所",
    "兽医",
    "獸醫",
    "宠物医院",
    "寵物醫院",
    "动物医院",
    "動物醫院",
    "vet",
    "veterinary",
    "clinic",
)

GROOMER_HINTS = (
    "美容",
    "洗护",
    "洗護",
    "宠物美容",
    "寵物美容",
    "groomer",
    "grooming",
)

PLACE_HINTS = (
    "找",
    "推荐",
    "附近",
    "哪里",
    "哪间",
    "哪家",
    "地点",
    "is there",
    "are there",
    "find",
    "nearby",
    "where",
    *RESTAURANT_HINTS,
    *PARK_HINTS,
    *MALL_HINTS,
    *CLINIC_HINTS,
    *GROOMER_HINTS,
)

PLACE_TRIGGERS = (
    "找",
    "推荐",
    "附近",
    "哪",
    "有没有",
    "有沒有",
    "is there",
    "are there",
    "find",
    "nearby",
    "where",
    "restaurant",
    "cafe",
    "食肆",
    "餐厅",
    "公園",
    "公园",
    "pet garden",
    "dog garden",
    "pet park",
    "dog park",
    "park",
    "parks",
    "商场",
    "商場",
    "mall",
    "诊所",
    "診所",
    "兽医",
    "獸醫",
    "vet",
    "clinic",
    "美容",
    "groom",
)


def hint_in_text(text: str, hint: str) -> bool:
    raw = text or ""
    if not hint:
        return False
    if re.search(r"[A-Za-z]", hint):
        lower = raw.lower()
        needle = hint.lower()
        if " " in needle:
            return needle in lower
        return re.search(rf"\b{re.escape(needle)}\b", lower) is not None
    return hint in raw


def any_hint(text: str, hints: tuple[str, ...]) -> bool:
    return any(hint_in_text(text, hint) for hint in hints)


def classify_intent(text: str) -> str:
    """
    Returns one of: out_of_scope | knowledge | place | unclear
    """
    raw = (text or "").strip()
    if not raw:
        return "unclear"

    if any_hint(raw, OUT_OF_SCOPE_HINTS):
        return "out_of_scope"

    if detect_cuisine_in_text(raw):
        return "place"

    place_score = sum(1 for h in PLACE_HINTS if hint_in_text(raw, h))
    knowledge_score = sum(1 for h in KNOWLEDGE_HINTS if hint_in_text(raw, h))
    park_hit = any_hint(raw, PARK_HINTS)
    restaurant_hit = any_hint(raw, RESTAURANT_HINTS)
    district_hit = detect_district_in_text(raw) is not None

    if place_score >= 1 and (any_hint(raw, PLACE_TRIGGERS) or district_hit):
        if any(k in raw for k in ("规则", "守则", "注意事项", "怎么", "如何", "可否", "可以吗", "能不能")):
            if knowledge_score >= 1 and not park_hit and not restaurant_hit:
                return "knowledge"
            if knowledge_score >= 1 and ("规则" in raw or "守则" in raw) and not (
                "找" in raw or "推荐" in raw or "有没有" in raw
            ):
                return "knowledge"
        return "place"

    if knowledge_score >= 1:
        return "knowledge"

    if any(k in raw for k in ("狗", "猫", "宠物", "寵物", "pet", "犬")):
        return "knowledge"

    return "out_of_scope"


def is_park_query(text: str) -> bool:
    return any_hint(text, PARK_HINTS)


def is_restaurant_query(text: str) -> bool:
    if any_hint(text, RESTAURANT_HINTS):
        return True
    return detect_cuisine_in_text(text) is not None


def is_mall_query(text: str) -> bool:
    return any_hint(text, MALL_HINTS)


def is_clinic_query(text: str) -> bool:
    return any_hint(text, CLINIC_HINTS)


def is_groomer_query(text: str) -> bool:
    return any_hint(text, GROOMER_HINTS)


def complementary_place_type(text: str) -> str | None:
    """Return search_places place_type if the query is mall/clinic/groomer."""
    if is_mall_query(text):
        return "mall"
    if is_clinic_query(text):
        return "clinic"
    if is_groomer_query(text):
        return "groomer"
    return None
