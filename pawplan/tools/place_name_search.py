"""Name lookup across restaurants, parks and complementary places."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from pawplan.database.db import get_connection
from pawplan.normalize import CUISINE_ALIASES, CUISINE_LABELS
from pawplan.sources import compact
from pawplan.tools.nearby import _coords_close, dedupe_places
from pawplan.tools.place_catalog import card_from_search_row

_SPACE_RE = re.compile(r"\s+")
_LATIN_RE = re.compile(r"[a-z]")
_PUNCT_RE = re.compile(r"[?？!！,，.。]")
_FILLER_RE = re.compile(r"(?<![0-9a-z])(?:is|a|an|the|to|for|of|my|i)(?![0-9a-z])")
_QUESTION_PHRASES = tuple(
    sorted(
        (
            "附近有什么",
            "附近有什麼",
            "附近有没有",
            "附近有沒有",
            "可以带狗吗",
            "可以帶狗嗎",
            "可以带狗",
            "可以帶狗",
            "允许大型犬进入吗",
            "允許大型犬進入嗎",
            "营业时间",
            "營業時間",
            "开放时间",
            "開放時間",
            "狗公园",
            "狗公園",
            "宠物公园",
            "寵物公園",
            "有什么",
            "有什麼",
            "有没有",
            "有沒有",
            "大型犬",
            "大型狗",
            "附近",
            "允许",
            "允許",
            "dog parks",
            "dog park",
            "pet parks",
            "pet park",
            "dog friendly",
            "allow dogs",
            "allows dogs",
            "dog policy",
            "tell me about",
            "what is",
            "where is",
            "nearby",
            "near",
            "what",
            "which",
            "where",
            "are",
            "does",
            "details",
            "吗",
            "嗎",
        ),
        key=len,
        reverse=True,
    )
)
_PLACE_CUES = (
    "附近",
    "周边",
    "周邊",
    "可以带",
    "可以帶",
    "带狗",
    "帶狗",
    "允许",
    "允許",
    "大型犬",
    "营业",
    "營業",
    "开放",
    "開放",
    "地址",
    "在哪",
    "哪里",
    "哪裡",
    "电话",
    "電話",
    "狗公园",
    "狗公園",
    "nearby",
    "address",
    "opening",
    "hours",
    "bring my dog",
    "dogs allowed",
    "dog park",
)
_GENERIC_FRAGMENTS = {
    "餐厅",
    "餐廳",
    "食肆",
    "公园",
    "公園",
    "商场",
    "商場",
    "诊所",
    "診所",
    "狗公园",
    "狗公園",
    "宠物公园",
    "寵物公園",
    "咖啡店",
    "咖啡厅",
    "咖啡廳",
    "咖啡馆",
    "咖啡館",
    "茶餐厅",
    "茶餐廳",
    "日本料理",
    "日本菜",
    "西餐厅",
    "西餐廳",
    "面包店",
    "麵包店",
    "甜品店",
    "酒楼",
    "酒樓",
    "宠物店",
    "寵物店",
    "宠物医院",
    "寵物醫院",
    "动物医院",
    "動物醫院",
    "cafe",
    "coffee",
    "coffee shop",
    "restaurant",
    "park",
    "mall",
    "bakery",
    "clinic",
    "vet",
}
_NAME_STOPWORDS = set(_GENERIC_FRAGMENTS) | {
    "咖啡",
}
_COMMON_ENGLISH_WORDS = {
    "chill",
    "still",
    "match",
    "bound",
    "happy",
    "grove",
    "hands",
    "years",
    "shift",
    "tales",
    "sunset",
    "element",
    "anytime",
    "pause",
    "spices",
    "trinity",
    "minimal",
    "neighbor",
    "parkview",
    "whole",
    "good",
    "unique",
    "question",
    "allow",
    "allowed",
    "require",
    "park",
    "parks",
    "dog",
    "dogs",
    "cafe",
    "coffee",
    "mall",
    "shop",
    "place",
    "house",
    "garden",
}


def normalize_place_name(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "")
    text = text.replace("＆", "&").replace("＋", "+")
    text = text.casefold()
    text = _SPACE_RE.sub(" ", text).strip()
    return text


def _cuisine_terms() -> set[str]:
    terms = set(CUISINE_ALIASES)
    for zh, en in CUISINE_LABELS.values():
        terms.add(normalize_place_name(zh))
        terms.add(normalize_place_name(en))
    return terms


_CUISINE_TERMS = _cuisine_terms()


def _name_usable(normalized: str) -> bool:
    compact_name = normalized.replace(" ", "").replace("&", "").replace("+", "")
    if compact_name in _NAME_STOPWORDS or normalized in _NAME_STOPWORDS:
        return False
    if compact_name in CUISINE_ALIASES or normalized in CUISINE_ALIASES:
        return False
    if len(compact_name) >= 3:
        return True
    return any(ch.isdigit() for ch in compact_name) and len(compact_name) >= 2


def _latin_letters(value: str) -> str:
    return "".join(ch for ch in value if "a" <= ch <= "z")


def _is_short_latin_name(normalized: str) -> bool:
    if any(ch.isdigit() for ch in normalized):
        return False
    letters = _latin_letters(normalized)
    if not letters or len(letters) > 4:
        return False
    return not any("\u4e00" <= ch <= "\u9fff" for ch in normalized)


def _is_common_english_shop_name(normalized: str) -> bool:
    if any("\u4e00" <= ch <= "\u9fff" for ch in normalized):
        return False
    letters = _latin_letters(normalized)
    compact_name = normalized.replace(" ", "")
    return bool(letters) and compact_name == letters and letters in _COMMON_ENGLISH_WORDS


def _needs_restricted_match(normalized: str) -> bool:
    return _is_short_latin_name(normalized) or _is_common_english_shop_name(normalized)


def _has_place_cue(query: str) -> bool:
    raw = query or ""
    lowered = raw.casefold()
    return any(cue in raw or cue in lowered for cue in _PLACE_CUES)


def _query_is_basically_name(needle: str, name: str) -> bool:
    core = re.sub(r"[^\w\u4e00-\u9fff+&]+", " ", needle, flags=re.UNICODE)
    core = _SPACE_RE.sub(" ", core).strip()
    return core == name


def _boundary_contains(haystack: str, name: str) -> bool:
    if not name or not haystack:
        return False
    if _LATIN_RE.search(name) or any(ch.isdigit() for ch in name):
        pattern = r"(?<![0-9a-z])" + re.escape(name) + r"(?![0-9a-z])"
        return re.search(pattern, haystack) is not None
    return name in haystack


def _place_inquiry_about(name: str, query: str) -> bool:
    needle = normalize_place_name(query)
    escaped = re.escape(name)
    patterns = (
        rf"^(?:is|are)\s+{escaped}(?:\s+(?:dog|pet|open|a|an|the|mall)\b|\s*[?？!！.。]*$)",
        rf"^does\s+{escaped}\s+(?:allow|allows|have|accept|permit)\b",
        rf"^(?:where is|what is|tell me about|how about)\s+{escaped}(?:\s+mall)?\s*[?？!！.。]*$",
        rf"(?<![0-9a-z]){escaped}\s+(?:mall|dog friendly|dog policy|policy|details|可以带狗|可以帶狗|在哪)",
        rf"\b(?:bring|take)\b.{{0,24}}\bto\s+{escaped}\b",
    )
    return any(re.search(pattern, needle) for pattern in patterns)


def _restricted_name_allowed(name: str, needle: str, query: str) -> bool:
    if _query_is_basically_name(needle, name):
        return True
    if _place_inquiry_about(name, query):
        return True
    return _has_place_cue(query) and _boundary_contains(needle, name)


def _name_matches_query(name: str, needle: str, query: str) -> bool:
    if not name or not _name_usable(name):
        return False
    if not _boundary_contains(needle, name):
        return False
    if _needs_restricted_match(name):
        return _restricted_name_allowed(name, needle, query)
    return True


def _strip_question_words(needle: str) -> str:
    text = needle
    for phrase in _QUESTION_PHRASES:
        if _LATIN_RE.search(phrase):
            text = re.sub(rf"(?<![0-9a-z]){re.escape(phrase)}(?![0-9a-z])", " ", text)
        else:
            text = text.replace(phrase, " ")
    text = _PUNCT_RE.sub(" ", text)
    text = _FILLER_RE.sub(" ", text)
    return _SPACE_RE.sub(" ", text).strip()


def _is_generic_fragment(fragment: str) -> bool:
    compact_fragment = fragment.replace(" ", "")
    if fragment in _GENERIC_FRAGMENTS or compact_fragment in _GENERIC_FRAGMENTS:
        return True
    if fragment in _CUISINE_TERMS or compact_fragment in _CUISINE_TERMS:
        return True
    if fragment in _NAME_STOPWORDS or compact_fragment in _NAME_STOPWORDS:
        return True
    return False


def _fragment_distinctive(fragment: str) -> bool:
    if not fragment or _is_generic_fragment(fragment):
        return False
    compact_fragment = fragment.replace(" ", "")
    if any(ch.isdigit() for ch in fragment) or "+" in fragment:
        return len(compact_fragment) >= 2
    chinese = sum(1 for ch in fragment if "\u4e00" <= ch <= "\u9fff")
    if chinese >= 3:
        return True
    return len(_latin_letters(fragment)) >= 5


def _name_matches_fragment(name: str, fragment: str) -> bool:
    if not name or not fragment or not _name_usable(name) or _is_generic_fragment(fragment):
        return False
    if name == fragment:
        return True
    if name.startswith(fragment) and (
        len(name) == len(fragment) or not name[len(fragment)].isalnum() or fragment[-1].isdigit()
    ):
        return True
    if name.endswith(fragment) and (
        len(name) == len(fragment) or not name[-len(fragment) - 1].isalnum()
    ):
        return True
    if _boundary_contains(name, fragment):
        chinese = sum(1 for ch in fragment if "\u4e00" <= ch <= "\u9fff")
        return chinese >= 4 or len(_latin_letters(fragment)) >= 6 or any(ch.isdigit() for ch in fragment)
    return False


def _load_named_rows(conn) -> list[tuple[str, dict]]:
    rows: list[tuple[str, dict]] = []
    for row in conn.execute(
        """
        SELECT restaurant_id, name_en, name_zh, district, address,
               latitude, longitude, dog_permission, opening_hours_json,
               source_url, last_verified_at
        FROM restaurants
        WHERE dog_permission = 1
        """
    ):
        rows.append(("restaurants", dict(row)))
    try:
        park_rows = conn.execute(
            """
            SELECT park_id, park_type, name_en, name_zh, district, address,
                   facilities_json, opening_hours, phone, latitude, longitude,
                   source_url, last_verified_at
            FROM parks
            """
        ).fetchall()
    except Exception:
        park_rows = []
    for row in park_rows:
        rows.append(("parks", dict(row)))
    try:
        place_rows = conn.execute(
            """
            SELECT place_id, place_type, name_en, name_zh, district, address, phone,
                   latitude, longitude, opening_hours_json, pet_policy_json,
                   source_url, source_name, last_verified_at
            FROM places
            """
        ).fetchall()
    except Exception:
        place_rows = []
    for row in place_rows:
        rows.append(("places", dict(row)))
    return rows


def _mall_name_key(card: dict) -> str:
    raw = compact(card.get("name_zh") or "") or compact(card.get("name_en") or "") or compact(card.get("name") or "")
    for suffix in ("shoppingmall", "商场", "商場"):
        if raw.endswith(suffix) and len(raw) > len(suffix) + 1:
            raw = raw[: -len(suffix)]
            break
    return raw


def _prefer_mall(left: dict, right: dict) -> dict:
    def rank(card: dict) -> tuple:
        source = (card.get("source_name") or "").lower()
        place_id = card.get("place_id") or ""
        official = 0 if source == "mall_official" or place_id.startswith("mall_official_") else 1
        return (official, place_id)

    winner, other = (left, right) if rank(left) <= rank(right) else (right, left)
    item = dict(winner)
    merged = list(item.get("merged_place_ids") or [])
    if other.get("place_id") and other.get("place_id") != item.get("place_id"):
        merged.append(other["place_id"])
    merged.extend(other.get("merged_place_ids") or [])
    if merged:
        item["merged_place_ids"] = list(dict.fromkeys(merged))
    return item


def _same_mall_record(left: dict, right: dict) -> bool:
    left_key = _mall_name_key(left)
    right_key = _mall_name_key(right)
    if not left_key or left_key != right_key:
        return False
    if (left.get("district") or "") == (right.get("district") or ""):
        return True
    return _coords_close(left, right, max_km=0.2)


def _dedupe_name_hits(cards: list[dict]) -> list[dict]:
    malls: list[dict] = []
    others: list[dict] = []
    for card in cards:
        if card.get("category") != "malls" and card.get("place_type") != "mall":
            others.append(card)
            continue
        merged = False
        for index, existing in enumerate(malls):
            if _same_mall_record(existing, card):
                malls[index] = _prefer_mall(existing, card)
                merged = True
                break
        if not merged:
            malls.append(card)
    kept = dedupe_places(others)
    kept.extend(malls)
    return kept


def search_places_by_name(query: str, limit: int = 8) -> dict[str, Any]:
    needle = normalize_place_name(query)
    limit = max(1, min(int(limit), 12))
    if not needle:
        return {"query": query, "count": 0, "places": [], "match": "none"}

    conn = get_connection()
    try:
        raw_rows = _load_named_rows(conn)
    finally:
        conn.close()

    hits: list[tuple[int, dict]] = []
    for category, row in raw_rows:
        names = [normalize_place_name(row.get("name_zh")), normalize_place_name(row.get("name_en"))]
        matched = [name for name in names if _name_matches_query(name, needle, query)]
        if not matched:
            continue
        best = max(matched, key=len)
        card = card_from_search_row(row, category if category != "places" else "places")
        hits.append((len(best), card))

    if not hits:
        fragment = _strip_question_words(needle)
        if _fragment_distinctive(fragment):
            for category, row in raw_rows:
                names = [normalize_place_name(row.get("name_zh")), normalize_place_name(row.get("name_en"))]
                matched = [name for name in names if _name_matches_fragment(name, fragment)]
                if not matched:
                    continue
                card = card_from_search_row(row, category if category != "places" else "places")
                hits.append((len(fragment), card))

    if not hits:
        return {"query": query, "count": 0, "places": [], "match": "none"}

    longest = max(score for score, _card in hits)
    chosen = [card for score, card in hits if score == longest]
    uniq = _dedupe_name_hits(chosen)
    uniq.sort(key=lambda card: (card.get("district") or "", card.get("address") or "", card.get("place_id") or ""))
    match = "unique" if len(uniq) == 1 else "multiple"
    return {
        "query": query,
        "count": len(uniq),
        "places": uniq[:limit] if match == "multiple" else uniq,
        "match": match,
    }
