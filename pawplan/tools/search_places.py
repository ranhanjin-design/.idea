"""Search complementary places (malls, vets, groomers) from GoPaw-backed table."""

from __future__ import annotations

from pawplan.database.locations import all_locations, category_name
from pawplan.normalize import normalize_district
from pawplan.sources import place_source_order

# User-facing groups → stored place_type values
PLACE_TYPE_GROUPS: dict[str, tuple[str, ...]] = {
    "mall": ("mall",),
    "vet": ("vet", "dental", "emergency"),
    "clinic": ("vet", "dental", "emergency"),
    "groomer": ("groomer",),
    "grooming": ("groomer",),
}

PLACE_TYPE_ALIASES: dict[str, str] = {
    "mall": "mall",
    "商场": "mall",
    "商場": "mall",
    "购物中心": "mall",
    "購物中心": "mall",
    "shopping mall": "mall",
    "vet": "vet",
    "clinic": "clinic",
    "veterinary": "vet",
    "兽医": "vet",
    "獸醫": "vet",
    "宠物诊所": "clinic",
    "寵物診所": "clinic",
    "诊所": "clinic",
    "診所": "clinic",
    "宠物医院": "clinic",
    "寵物醫院": "clinic",
    "hospital": "clinic",
    "emergency": "clinic",
    "dental": "clinic",
    "groomer": "groomer",
    "grooming": "groomer",
    "美容": "groomer",
    "洗护": "groomer",
    "洗護": "groomer",
    "宠物美容": "groomer",
    "寵物美容": "groomer",
}


def normalize_place_type(place_type: str | None) -> str | None:
    if not place_type:
        return None
    raw = place_type.strip().lower().replace("-", " ").replace("_", " ")
    compact = raw.replace(" ", "")
    if place_type in PLACE_TYPE_ALIASES:
        return PLACE_TYPE_ALIASES[place_type]
    if raw in PLACE_TYPE_ALIASES:
        return PLACE_TYPE_ALIASES[raw]
    if compact in {k.replace(" ", "") for k in PLACE_TYPE_ALIASES}:
        for key, group in PLACE_TYPE_ALIASES.items():
            if key.replace(" ", "") == compact:
                return group
    if raw in PLACE_TYPE_GROUPS:
        return raw
    return raw.replace(" ", "_")


def search_places(
    district: str,
    place_type: str | None = None,
    limit: int = 5,
) -> dict:
    """Search GoPaw-backed places by district and type. Parameterized only."""
    limit = max(1, min(int(limit), 5))
    district_norm = normalize_district(district) or district
    type_group = normalize_place_type(place_type)

    if type_group in PLACE_TYPE_GROUPS:
        types = PLACE_TYPE_GROUPS[type_group]
        candidates = all_locations(category_name(types[0]), district_norm)
        places = [r for r in candidates if any(t in types for t in r.get('place_types', [r['place_type']]))]
    elif type_group:
        places = []
    else:
        places = [r for r in all_locations(district=district_norm) if r['entity_type'] == 'place']
    places.sort(key=lambda r: (place_source_order(r), r['place_id']))
    places = places[:limit]
    sources = {p.get("source_name") for p in places}
    if type_group in {"vet", "clinic"}:
        source_note = (
            "优先使用渔护署兽医诊所名单，未匹配者使用诊所自有网页或第三方详情。"
            "官方名单并非完整名册，仅核对诊所身份及地址；急诊、牙科和24小时服务须向诊所确认。"
        )
    elif type_group in {"groomer", "grooming"}:
        source_note = (
            "使用店铺自有网页或第三方美容店详情；渔护署宠物店牌照不能证明提供美容服务。"
        )
    elif type_group == "mall" and "mall_official" in sources:
        source_note = (
            "Prefer venue-owned mall pet policy pages (Tier 2). "
            "DogDogHK / GoPaw fill gaps as Tier 3 community directories. "
            "No government pet-friendly mall register — re-check before visiting."
        )
    elif type_group == "mall" and "dogdoghk" in sources:
        source_note = (
            "Community mall directory from DogDogHK (Tier 3; ~46 HK malls). "
            "Not a government list — prefer linked venue policy pages when available."
        )
    elif type_group in {"groomer", "grooming"} and "petcircle" in sources:
        source_note = (
            "Community groomer directory from PetCircle HK (Tier 3; ~260 shops). "
            "Not the AFCD licensed pet-shop register — confirm services before booking."
        )
    else:
        source_note = (
            "Complementary venue directory (GoPaw / curated). "
            "Not a government list; verify access rules before visiting."
        )

    return {
        "query": {
            "district": district_norm,
            "place_type": type_group,
            "limit": limit,
        },
        "count": len(places),
        "source_note": source_note,
        "places": places,
    }
