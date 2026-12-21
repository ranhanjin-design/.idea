"""Parse LCSD park opening-hours text and requested visit times."""

from __future__ import annotations

import re

_CN_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "兩": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_ALWAYS_OPEN = re.compile(
    r"(24\s*小時|24\s*小时|24\s*hours|全日開放|全日开放|全日)",
    re.IGNORECASE,
)
_UNRELIABLE = re.compile(r"(暫停開放|暂停开放|關閉期間|关闭期间|維修|维修)")
_RANGE_HM = re.compile(
    r"(?P<sh>\d{1,2})(?P<sm>\d{2})\s*[-–至到]\s*(?P<eh>\d{1,2})(?P<em>\d{2})"
)
_RANGE_ZH = re.compile(
    r"(?P<sp>上午|早上|早晨|中午|下午|晚上|傍晚|凌晨)?"
    r"(?P<sh>\d{1,2}|[零〇一二兩两三四五六七八九十]{1,3})"
    r"時"
    r"(?:(?P<sm>\d{1,2})分)?"
    r"至"
    r"(?P<ep>翌日上午|翌日早上|上午|早上|早晨|中午|下午|晚上|傍晚|凌晨)?"
    r"(?P<eh>\d{1,2}|[零〇一二兩两三四五六七八九十]{1,3})"
    r"時"
    r"(?:(?P<em>\d{1,2})分)?"
)

_ASK_TIME = (
    re.compile(r"\b(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ampm>am|pm)\b", re.I),
    re.compile(r"\b(?P<h>\d{1,2}):(?P<m>\d{2})\b"),
    re.compile(r"(?P<p>晚上|傍晚|下午|凌晨|上午|早上)\s*(?P<h>\d{1,2}|[零〇一二兩两三四五六七八九十]{1,3})\s*(?:點|点|時|时)?"),
    re.compile(r"(?P<h>\d{1,2})\s*(?:點|点)(?:\s*(?P<m>\d{1,2})\s*分)?"),
)


def _to_int(token: str | None) -> int | None:
    if token is None or token == "":
        return None
    raw = str(token).strip()
    if raw.isdigit():
        return int(raw)
    if raw in _CN_DIGITS:
        return _CN_DIGITS[raw]
    if raw.startswith("十") and len(raw) <= 2:
        tail = _CN_DIGITS.get(raw[1], 0) if len(raw) == 2 else 0
        return 10 + tail
    if raw.endswith("十") and len(raw) == 2:
        head = _CN_DIGITS.get(raw[0])
        return None if head is None else head * 10
    if len(raw) == 3 and raw[1] == "十":
        head = _CN_DIGITS.get(raw[0])
        tail = _CN_DIGITS.get(raw[2], 0)
        if head is None:
            return None
        return head * 10 + tail
    return None


def _apply_period(hour: int, period: str | None) -> int:
    if hour is None:
        return hour
    p = period or ""
    if p in {"晚上", "傍晚"} and hour < 12:
        return hour + 12
    if p == "下午" and 1 <= hour <= 11:
        return hour + 12
    if p == "中午" and hour < 11:
        return hour + 12
    if p in {"凌晨"} and hour == 12:
        return 0
    if p in {"翌日上午", "翌日早上"}:
        return hour + 24 if hour < 12 else hour
    if p in {"晚上", "傍晚"} and hour == 12:
        return 24
    return hour


def parse_clock_minutes(hour: int, minute: int = 0) -> int:
    return max(0, hour) * 60 + max(0, min(int(minute or 0), 59))


def parse_requested_minutes(text: str) -> int | None:
    raw = text or ""
    for pat in _ASK_TIME:
        match = pat.search(raw)
        if not match:
            continue
        hour = _to_int(match.groupdict().get("h"))
        minute = _to_int(match.groupdict().get("m") or "0") or 0
        if hour is None:
            continue
        ampm = (match.groupdict().get("ampm") or "").lower()
        period = match.groupdict().get("p")
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        else:
            hour = _apply_period(hour, period)
        if hour > 24:
            hour -= 24
        if 0 <= hour <= 24:
            return parse_clock_minutes(hour if hour < 24 else 23, 59 if hour == 24 else minute)
    return None


def parse_opening_hours(hours: str | None) -> dict:
    text = (hours or "").strip()
    if not text:
        return {"status": "unknown", "start": None, "end": None}
    if _UNRELIABLE.search(text):
        return {"status": "unparseable", "start": None, "end": None}
    if _ALWAYS_OPEN.search(text) and "至" not in text and "-" not in text:
        return {"status": "always", "start": 0, "end": 24 * 60}
    hm = _RANGE_HM.search(text)
    if hm:
        start = parse_clock_minutes(int(hm.group("sh")), int(hm.group("sm")))
        end_h = int(hm.group("eh"))
        end_m = int(hm.group("em"))
        end = parse_clock_minutes(end_h, end_m)
        if end_h == 24:
            end = 24 * 60
        return {"status": "range", "start": start, "end": end}
    zh = _RANGE_ZH.search(text)
    if zh:
        sh = _to_int(zh.group("sh"))
        eh = _to_int(zh.group("eh"))
        if sh is None or eh is None:
            return {"status": "unparseable", "start": None, "end": None}
        sm = _to_int(zh.group("sm") or "0") or 0
        em = _to_int(zh.group("em") or "0") or 0
        start_h = _apply_period(sh, zh.group("sp") or "上午")
        end_period = zh.group("ep")
        end_h = _apply_period(eh, end_period)
        if end_period in {"凌晨", "晚上"} and eh == 12:
            end_h = 24
        if end_period in {None, ""} and start_h >= 12 and eh <= 12:
            end_h = eh + 12 if eh < 12 else eh
        start = parse_clock_minutes(start_h, sm)
        end = parse_clock_minutes(end_h, em)
        if end_h == 24:
            end = 24 * 60
        return {"status": "range", "start": start, "end": end}
    if _ALWAYS_OPEN.search(text):
        return {"status": "always", "start": 0, "end": 24 * 60}
    return {"status": "unparseable", "start": None, "end": None}


def is_open_at(hours: str | None, minutes: int) -> bool:
    parsed = parse_opening_hours(hours)
    if parsed["status"] == "always":
        return True
    if parsed["status"] != "range":
        return False
    start = int(parsed["start"])
    end = int(parsed["end"])
    t = int(minutes)
    if end <= start:
        return t >= start or t < end
    if end >= 24 * 60:
        return start <= t <= 24 * 60 - 1 or t == 0
    return start <= t < end
