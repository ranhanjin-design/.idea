import json
import os
from typing import Any

from openai import OpenAI

from pawplan.agent.dev_fallback import _cards_from_trace, run_dev_answer, try_followup_from_history
from pawplan.agent.logutil import log_event
from pawplan.agent.prompts import SYSTEM_PROMPT
from pawplan.agent.tools_schema import TOOLS
from pawplan.tools.map_link import map_href_for_search, map_href_from_trace
from pawplan.tools.navigation import get_directions
from pawplan.tools.nearby import search_nearby
from pawplan.tools.place_catalog import card_from_search_row, get_place
from pawplan.tools.place_name_search import search_places_by_name
from pawplan.tools.place_reason import decorate_place_cards
from pawplan.tools.search_knowledge import search_knowledge
from pawplan.tools.search_parks import search_parks
from pawplan.tools.search_places import search_places
from pawplan.tools.search_restaurants import search_restaurants

_ALLOWED_HISTORY_ROLES = {"user", "assistant"}
_HISTORY_TURN_CAP = 12
_HISTORY_CONTENT_MAX = 4000


def _sanitize_history(history: list | None) -> list[dict[str, str]]:
    if not history:
        return []
    cleaned: list[dict[str, str]] = [] # Prepare an empty list
    for item in history:
        # isinstance is used to check the type of parameter,
        # in this case, if item is a dict return True, and vice visa.
        if isinstance(item, dict):
            role = item.get("role")
            content = item.get("content")
        else:
            role = getattr(item, "role", None)
            content = getattr(item, "content", None)
        if role not in _ALLOWED_HISTORY_ROLES:
            continue
        text = str(content or "").strip() # Change the content into string
        if not text:
            continue
        cleaned.append({"role": role, 
                        "content": text[:_HISTORY_CONTENT_MAX]})
    return cleaned[-_HISTORY_TURN_CAP:] # Return the last 12 questions only, cleaned[-12:].


def _as_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(lo, min(hi, number))


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _dispatch_tool(name: str, arguments: dict[str, Any]) -> dict:
    args = arguments if isinstance(arguments, dict) else {}
    if name == "search_knowledge":
        query = str(args.get("query") or "").strip()
        if not query:
            return {"query": query, "count": 0, "documents": [], "error": "missing_query"}
        return search_knowledge(query, _as_int(args.get("limit"), 3, 1, 5))
    if name == "search_parks":
        district = str(args.get("district") or "").strip()
        if not district:
            return {"count": 0, "parks": [], "error": "missing_district"}
        kwargs: dict[str, Any] = {
            "district": district,
            "limit": _as_int(args.get("limit"), 5, 1, 5),
            "require_dog_latrine": bool(args.get("require_dog_latrine")),
        }
        if args.get("park_type"):
            kwargs["park_type"] = args.get("park_type")
        if args.get("open_at") not in (None, ""):
            kwargs["open_at"] = args.get("open_at")
        return search_parks(**kwargs)
    if name == "search_places":
        district = str(args.get("district") or "").strip()
        if not district:
            return {"count": 0, "places": [], "error": "missing_district"}
        kwargs = {
            "district": district,
            "limit": _as_int(args.get("limit"), 5, 1, 5),
        }
        if args.get("place_type"):
            kwargs["place_type"] = args["place_type"]
        return search_places(**kwargs)
    if name == "search_restaurants":
        district = str(args.get("district") or "").strip()
        if not district:
            return {"count": 0, "restaurants": [], "error": "missing_district"}
        kwargs = {
            "district": district,
            "limit": _as_int(args.get("limit"), 5, 1, 5),
        }
        if args.get("cuisine"):
            kwargs["cuisine"] = args["cuisine"]
        return search_restaurants(**kwargs)
    if name == "search_places_by_name":
        query = str(args.get("query") or "").strip()
        if not query:
            return {"query": query, "count": 0, "places": [], "match": "none", "error": "missing_query"}
        return search_places_by_name(query, _as_int(args.get("limit"), 8, 1, 12))
    if name == "get_place":
        place = get_place(str(args.get("place_id") or ""))
        return {"count": 1 if place else 0, "place": place}
    if name == "search_nearby":
        return search_nearby(
            str(args.get("place_id") or ""),
            str(args.get("category") or "parks"),
            radius_km=_as_float(args.get("radius_km"), 3.0),
            limit=_as_int(args.get("limit"), 5, 1, 8),
            park_type=args.get("park_type"),
            require_dog_latrine=bool(args.get("require_dog_latrine")),
        )
    if name == "get_directions":
        return get_directions(
            str(args.get("place_id") or ""),
            origin=args.get("origin"),
        )
    return {"error": "unknown_tool", "name": name}


def _cards_from_tool_result(name: str, result: dict) -> list[dict]:
    if name == "search_restaurants":
        return [card_from_search_row(row, "restaurants") for row in result.get("restaurants") or []]
    if name == "search_parks":
        return [card_from_search_row(row, "parks") for row in result.get("parks") or []]
    if name == "search_places":
        return [card_from_search_row(row, "places") for row in result.get("places") or []]
    if name == "search_places_by_name":
        return list(result.get("places") or [])
    if name == "search_nearby":
        cards = []
        if result.get("origin"):
            cards.append(result["origin"])
        cards.extend(result.get("places") or [])
        return cards
    if name in {"get_place", "get_directions"} and result.get("place"):
        return [result["place"]]
    return []


def run_agent(
    user_question: str,
    history: list | None = None,
    place_id: str | None = None,
) -> dict:
    """
    Returns {"reply": str, "mode": "...", "tool_trace": list, "places": list}.
    """
    sanitized = _sanitize_history(history)
    selected = (place_id or "").strip() or None

    # Short replies like "1" must not depend on the model remembering options.
    followed = try_followup_from_history(user_question, sanitized)
    if followed is not None:
        reply, trace = followed
        log_event(
            {
                "mode": "followup",
                "user": user_question,
                "tool_trace": trace,
                "reply_preview": reply[:240],
            }
        )
        places = decorate_place_cards(_cards_from_trace(trace))
        return {
            "reply": reply,
            "mode": "followup",
            "tool_trace": trace,
            "places": places,
            "map_mode": "results",
            "map_href": map_href_from_trace(trace, places, "results"),
        }

    force_dev = os.environ.get("PAWPLAN_FORCE_DEV", "").strip() in {"1", "true", "TRUE", "yes"}
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if force_dev or not api_key:
        result = run_dev_answer(user_question, history=sanitized, place_id=selected)
        log_event(
            {
                "mode": "dev",
                "user": user_question,
                "place_id": selected,
                "tool_trace": result["tool_trace"],
                "reply_preview": result["reply"][:240],
            }
        )
        places = result.get("places") or []
        map_mode = result.get("map_mode") or "results"
        return {
            "reply": result["reply"],
            "mode": "dev",
            "tool_trace": result["tool_trace"],
            "places": places,
            "selected_place": result.get("selected_place"),
            "map_mode": map_mode,
            "map_href": result.get("map_href")
            or map_href_from_trace(result["tool_trace"], places, map_mode),
        }

    max_steps = int(os.environ.get("MAX_TOOL_STEPS", "4"))
    client = OpenAI(
        api_key=api_key,
        base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
    )
    model = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

    system = SYSTEM_PROMPT
    selected_place = get_place(selected) if selected else None
    if selected_place:
        system += (
            "\nThe user currently selected this place on the map. "
            "Use get_place / search_nearby / get_directions with this place_id. "
            f"Selected place JSON: {json.dumps(selected_place, ensure_ascii=False)}"
        )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        *sanitized,
        {"role": "user", "content": user_question},
    ]
    tool_trace: list[dict] = []
    places: list[dict] = [selected_place] if selected_place else []

    for _ in range(max_steps):
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=TOOLS,
        )
        message = response.choices[0].message

        if not message.tool_calls:
            reply = message.content or ""
            log_event(
                {
                    "mode": "deepseek",
                    "user": user_question,
                    "tool_trace": tool_trace,
                    "reply_preview": reply[:240],
                }
            )
            cards = decorate_place_cards(places)
            map_mode = "nearby" if any(item.get("tool") == "search_nearby" for item in tool_trace) else "results"
            return {
                "reply": reply,
                "mode": "deepseek",
                "tool_trace": tool_trace,
                "places": cards,
                "selected_place": selected_place,
                "map_mode": map_mode,
                "map_href": map_href_from_trace(tool_trace, cards, map_mode),
            }

        messages.append(message.model_dump(exclude_none=True))

        for call in message.tool_calls:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            result = _dispatch_tool(call.function.name, args)
            if call.function.name == "search_restaurants":
                used = {
                    "district": args.get("district"),
                    "limit": int(args.get("limit", 5)),
                }
                if args.get("cuisine"):
                    used["cuisine"] = args["cuisine"]
            else:
                used = args
            trace_item = {
                "tool": call.function.name,
                "arguments": used,
                "result_count": result.get("count"),
            }
            if result.get("total") is not None:
                trace_item["total"] = result.get("total")
            href = map_href_for_search(call.function.name, used, result)
            if href:
                trace_item["map_href"] = href
            tool_trace.append(trace_item)
            places.extend(_cards_from_tool_result(call.function.name, result))
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                }
            )

    reply = "The request could not be completed within the maximum number of allowed tool calls; please simplify your question and try again."
    log_event(
        {
            "mode": "deepseek",
            "user": user_question,
            "tool_trace": tool_trace,
            "reply_preview": reply,
            "error": "tool_step_limit",
        }
    )
    cards = decorate_place_cards(places)
    map_mode = "nearby" if any(item.get("tool") == "search_nearby" for item in tool_trace) else "results"
    return {
        "reply": reply,
        "mode": "deepseek",
        "tool_trace": tool_trace,
        "places": cards,
        "selected_place": selected_place,
        "map_mode": map_mode,
        "map_href": map_href_from_trace(tool_trace, cards, map_mode),
    }
