"""Map links for chat results. District searches open the filtered map."""

from __future__ import annotations

from urllib.parse import urlencode

PLACE_CATEGORY = {
    "mall": "malls",
    "clinic": "vets",
    "vet": "vets",
    "groomer": "groomers",
    "grooming": "groomers",
}


def district_explore_href(
    category: str,
    district: str,
    park_type: str | None = None,
) -> str:
    params = {"category": category, "district": district}
    if park_type in {"pet_garden", "inclusive_park"}:
        params["park_type"] = park_type
    return "/explore?" + urlencode(params)


def ids_explore_href(place_ids: list[str]) -> str:
    ids = [str(item).strip() for item in place_ids if str(item).strip()]
    if not ids:
        return "/explore"
    return "/explore?ids=" + ",".join(ids)


def shown_list_header(
    *,
    total: int,
    shown: int,
    scope: str,
    unit: str,
    noun: str,
    found_prefix: str,
) -> str:
    if total > shown:
        return f"{scope}有 {total} {unit}{noun}，先列出 {shown} {unit}。"
    return f"{found_prefix} {shown} {unit}{noun}："


def map_href_for_search(tool: str, args: dict | None, result: dict | None) -> str | None:
    """District searches open the filtered map; nearby or unfilterable subsets keep ids."""
    args = args or {}
    result = result or {}
    match_mode = result.get("match_mode")
    if tool == "search_restaurants":
        if args.get("cuisine"):
            return ids_explore_href(list(result.get("match_place_ids") or []))
        rows = result.get("restaurants") or []
        if match_mode == "nearby":
            return ids_explore_href([row.get("place_id") or "" for row in rows])
        district = str(args.get("district") or "").strip()
        return district_explore_href("restaurants", district) if district else None
    if tool == "search_parks":
        rows = result.get("parks") or []
        district = str(args.get("district") or "").strip()
        if (
            match_mode == "nearby"
            or args.get("open_at") not in (None, "")
            or args.get("require_dog_latrine")
        ):
            return ids_explore_href(
                [row.get("place_id") or f"park:{row.get('park_id')}" for row in rows]
            )
        park_type = args.get("park_type")
        return (
            district_explore_href("parks", district, park_type if isinstance(park_type, str) else None)
            if district
            else None
        )
    if tool == "search_places":
        rows = result.get("places") or []
        if match_mode == "nearby":
            return ids_explore_href([row.get("place_id") or "" for row in rows])
        district = str(args.get("district") or "").strip()
        category = PLACE_CATEGORY.get(str(args.get("place_type") or "").strip(), "malls")
        return district_explore_href(category, district) if district else None
    return None


def map_href_from_trace(
    trace: list[dict] | None,
    places: list[dict] | None,
    map_mode: str | None,
) -> str | None:
    if not places:
        return None
    if map_mode == "nearby" or any(item.get("tool") == "search_nearby" for item in trace or []):
        return ids_explore_href([item.get("place_id") or "" for item in places])
    for item in reversed(trace or []):
        href = item.get("map_href")
        if href:
            return href
    return ids_explore_href([item.get("place_id") or "" for item in places])
