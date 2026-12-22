"""Stable positions in a district search, independent of the chat preview size."""
import re
from dataclasses import dataclass
from typing import Literal

from pawplan.agent.intent import is_park_query, is_restaurant_query
from pawplan.normalize import detect_cuisine_in_text, detect_district_in_text
from pawplan.tools.search_limits import CHAT_PAGE, MAX_RESULTS
from pawplan.tools.search_parks import search_parks
from pawplan.tools.search_restaurants import search_restaurants

SEARCHES = {"search_parks": search_parks, "search_restaurants": search_restaurants}


@dataclass
class CatalogPosition:
    tool: Literal["search_parks", "search_restaurants"]
    district: str
    cuisine: str | None = None
    park_type: str | None = None
    require_dog_latrine: bool = False
    end: int = 0

    def arguments(self):
        args = {"district": self.district}
        if self.tool == "search_restaurants":
            if self.cuisine:
                args["cuisine"] = self.cuisine
        else:
            if self.park_type:
                args["park_type"] = self.park_type
            args["require_dog_latrine"] = self.require_dog_latrine
        return args


def wants_all(question):
    text = question.casefold()
    if re.search(r'不要(?:列出)?全部|不用(?:列出)?所有|\bnot all\b', text):
        return False
    return bool(re.search(r'全部|所有|全都|完整(?:名单|清單|清单|列表)|全[部數数]|都列出|一[次口气氣]+列[完出]|'
                          r'\b(?:all|every|everything|entire|(?:full|complete)\s+list)\b', text))


def requested_count(question, default):
    """Only read counts attached to a recommendation or a venue classifier."""
    if wants_all(question):
        return MAX_RESULTS
    numbers = "one two three four five six seven eight nine ten".split()
    values = {**dict(zip(numbers, range(1, 11))), **dict(zip("一二三四五六七八九十", range(1, 11))), "两": 2, "兩": 2}
    match = re.search(r"(?<![0-9第])([0-9]{1,2}|[一二三四五六七八九十两兩])\s*[家个個间間座处處所]"
                      r"|\b(?:recommend|suggest|show me|find|top)\s+(\d{1,2}|" + "|".join(numbers) + r")\b",
                      question.casefold())
    if not match:
        return default
    raw = match[1] or match[2]
    return min(20, int(raw) if raw.isdigit() else values[raw]) or default


def page(tool, args, start=0, size=CHAT_PAGE, question=""):
    """Search the entire district before selecting records for the conversation."""
    args = {**args, "limit": MAX_RESULTS}
    result = SEARCHES[tool](**args)
    key = tool.removeprefix("search_")
    rows = result[key]
    # A named branch may be anywhere in the sorted catalog.
    if wants_all(question):
        start, size = 0, len(rows)
    elif question:
        size = requested_count(question, size)
        text = question.casefold()
        matches = [i for i, row in enumerate(rows) if any(
            len(name) >= 3 and name.casefold() in text
            for name in (row.get("name_en") or "", row.get("name_zh") or "")
        )]
        if matches:
            start, size = matches[0], 1
            while size < len(matches) and matches[size] == start + size:
                size += 1
    shown = rows[start:start + size]
    end = start + len(shown)
    result.update({key: shown, "count": len(shown), "offset": start,
                   "has_more": end < result["total_count"]})
    position = CatalogPosition(tool, **{k: v for k, v in result["query"].items() if k != "limit"},
                               end=min(end, len(rows)))
    trace = {"tool": tool, "arguments": args, "result_count": len(shown),
             "place_ids": [r["place_id"] for r in shown if r.get("place_id")],
             "total_count": result["total_count"], "position": vars(position)}
    return result, trace


def summary(result):
    total = result["total_count"]
    counts = result.get("type_counts")
    kinds = (f"（宠物公园 {counts['pet_garden']} 个，宠物共享公园 {counts['inclusive_park']} 个"
             + (f"，GoPaw 待核实 {counts['community_park']} 个" if counts.get('community_park') else "")
             + "）" if counts else "")
    start = result["offset"]
    span = str(start + 1) if result["count"] == 1 else f"{start+1}–{start+result['count']}"
    hint = " 可回复「下一页」继续查看。" if result["has_more"] else ""
    return f"共 {total} 条匹配记录{kinds}，以下是第 {span} 条。{hint}"


def _number(raw):
    if raw.isdecimal():
        return int(raw)
    value = digit = 0
    for char in raw.replace("两", "二").replace("兩", "二").replace("〇", "零"):
        if char in "十百千":
            value += (digit or 1) * {"十": 10, "百": 100, "千": 1000}[char]
            digit = 0
        else:
            digit = "零一二三四五六七八九".index(char)
    return value + digit


def _from_text(text):
    district = detect_district_in_text(text)
    if not district:
        return None
    if is_park_query(text) or "公园" in text or "公園" in text:
        kind = "inclusive_park" if "共享" in text else None
        if "专用" in text or "專用" in text:
            kind = "pet_garden"
        return CatalogPosition("search_parks", district, park_type=kind,
                               require_dog_latrine=bool(re.search("狗[厕廁]", text)))
    if is_restaurant_query(text) or re.search("餐[厅廳]|食肆", text):
        return CatalogPosition("search_restaurants", district, cuisine=detect_cuisine_in_text(text))


def navigation(question, history):
    ordinal = re.search(r"第\s*([0-9０-９零〇一二两兩三四五六七八九十百千]{1,10})\s*(?:个|個|家|间|間|条|條|座|名|所|位|页|頁|$)", question.strip("？?。 "))
    more = re.fullmatch(r"(?:请|請)?(?:下一[页頁批]|再[来來]五[家个個]|[继繼][续續]|更多)[？?。！! ]*", question.strip())
    if not (ordinal or more):
        return None
    pos = _from_text(question)
    if not pos:
        # Older clients send only role/content. Recover the last displayed index.
        end = None
        for item in reversed(history or []):
            if item.get("role") == "assistant" and item.get("position"):
                pos = CatalogPosition(**item["position"])
                break
            if item.get("role") == "assistant":
                numbers = re.findall(r"(?m)^\s*(\d{1,5})[.、]", item["content"])
                if numbers and end is None:
                    end = int(numbers[-1])
            if item.get("role") == "user":
                pos = _from_text(item["content"])
                if pos:
                    pos.end = end or CHAT_PAGE
                    break
                if not re.search(r"第|下一|更多|继续|繼續|^1$", item["content"]):
                    break
    if not pos or pos.tool not in SEARCHES:
        return None
    if (is_park_query(question) and pos.tool != "search_parks") or (
        is_restaurant_query(question) and pos.tool != "search_restaurants"
    ):
        return None
    if more:
        return pos, pos.end, CHAT_PAGE
    n = _number(ordinal[1])
    size = CHAT_PAGE if ordinal[0].endswith(("页", "頁")) else 1
    return pos, (n - 1) * size, size
