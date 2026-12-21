"""Build category labels and recommendation reasons from stored fields."""

from __future__ import annotations

from typing import Any

from pawplan.tools.place_catalog import parse_json_field

CATEGORY_LABELS = {
    "pet_garden": "宠物公园",
    "inclusive_park": "宠物共享公园",
    "restaurant": "获准带狗食肆",
    "restaurants": "获准带狗食肆",
    "mall": "宠物友善商场",
    "malls": "宠物友善商场",
    "vet": "兽医诊所",
    "dental": "兽医诊所",
    "emergency": "兽医诊所",
    "clinic": "兽医诊所",
    "vets": "兽医诊所",
    "groomer": "宠物美容",
    "groomers": "宠物美容",
    "parks": "公园",
}


def category_label(card: dict) -> str:
    place_type = card.get("place_type") or ""
    if place_type in CATEGORY_LABELS:
        return CATEGORY_LABELS[place_type]
    category = card.get("category") or ""
    return CATEGORY_LABELS.get(category, "地点")


def facilities_text(card: dict) -> str:
    facilities = parse_json_field(card.get("facilities_json"))
    bits = []
    if facilities.get("has_dog_latrine") in (True, "true", 1, "1"):
        bits.append("有狗厕")
    zh = facilities.get("facilities_zh") or facilities.get("ancillary_zh")
    if zh:
        bits.append(str(zh))
    return "｜".join(bits)


def place_reason(card: dict) -> str:
    label = category_label(card)
    parts = [label]
    distance = card.get("distance_km")
    if isinstance(distance, (int, float)):
        parts.append(f"直线 {distance} km")
    if card.get("place_type") == "inclusive_park":
        parts.append("一般须牵绳")
    elif card.get("category") == "restaurants" and card.get("dog_permission") in (1, True, "1"):
        parts.append("食环署获准名单")
    if card.get("precision") == "suspicious":
        parts.append("坐标待核实")
    return "，".join(parts)


def decorate_place_card(card: dict) -> dict:
    item = dict(card)
    item["category_label"] = category_label(item)
    item["reason"] = place_reason(item)
    facilities = facilities_text(item)
    if facilities:
        item["facilities_text"] = facilities
    return item


def decorate_place_cards(cards: list[dict] | None) -> list[dict]:
    return [decorate_place_card(card) for card in cards or []]
