"""Build map direction links for a selected place."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from pawplan.tools.place_catalog import get_place


def directions_url(
    destination: str,
    origin: str | None = None,
) -> str:
    dest = quote(destination)
    if origin:
        return (
            "https://www.google.com/maps/dir/?api=1"
            f"&origin={quote(origin)}&destination={dest}"
        )
    return f"https://www.google.com/maps/dir/?api=1&destination={dest}"


def get_directions(
    place_id: str,
    origin: str | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
) -> dict[str, Any]:
    place = get_place(place_id)
    if not place:
        return {"ok": False, "error": "place_not_found", "place_id": place_id}
    if place.get("latitude") is None or place.get("longitude") is None:
        return {
            "ok": False,
            "error": "missing_coordinates",
            "place": place,
            "message": "这个地点缺少坐标，暂时无法打开导航。",
        }
    origin_text = (origin or "").strip() or None
    if origin_lat is not None and origin_lng is not None:
        origin_text = f"{origin_lat},{origin_lng}"

    approximate = place.get("precision") == "district_centroid"
    if approximate:
        dest_text = ", ".join(
            part for part in (place.get("name"), place.get("address"), place.get("district"), "Hong Kong") if part
        )
        note = (
            "当前地点坐标是分区近似位置，导航改用名称/地址检索，目的地仅供参考。"
            "公共交通是否允许携带宠物，需另查已核实规则。"
        )
        map_query = dest_text
    else:
        dest_text = f"{place['latitude']},{place['longitude']}"
        note = "这是一般路线导航。公共交通是否允许携带宠物，需另查已核实规则。"
        map_query = dest_text

    url = directions_url(dest_text, origin_text)
    return {
        "ok": True,
        "place": place,
        "origin": origin_text,
        "destination": {
            "place_id": place["place_id"],
            "name": place["name"],
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "precision": place.get("precision"),
            "query": dest_text,
        },
        "directions_url": url,
        "map_url": (
            "https://www.google.com/maps/search/?api=1"
            f"&query={quote(map_query)}"
        ),
        "approximate": approximate,
        "note": note,
    }
