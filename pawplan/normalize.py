"""District and cuisine normalization for PawPlan HK."""

from __future__ import annotations

DISTRICT_ALIASES: dict[str, str] = {
    # English FEHD / common variants
    "sha tin": "Sha Tin",
    "shatin": "Sha Tin",
    "mong kok": "Mong Kok",
    "mongkok": "Mong Kok",
    "yau tsim": "Yau Tsim Mong",
    "yau tsim mong": "Yau Tsim Mong",
    "tsim sha tsui": "Yau Tsim Mong",
    "jordan": "Yau Tsim Mong",
    "yau ma tei": "Yau Tsim Mong",
    "central/western": "Central/Western",
    "central & western": "Central/Western",
    "central and western": "Central/Western",
    "central": "Central/Western",
    "western": "Central/Western",
    "wan chai": "Wan Chai",
    "wanchai": "Wan Chai",
    "eastern": "Eastern",
    "southern": "Southern",
    "sham shui po": "Sham Shui Po",
    "kowloon city": "Kowloon City",
    "wong tai sin": "Wong Tai Sin",
    "kwun tong": "Kwun Tong",
    "tsuen wan": "Tsuen Wan",
    "tuen mun": "Tuen Mun",
    "yuen long": "Yuen Long",
    "north": "North",
    "tai po": "Tai Po",
    "sai kung": "Sai Kung",
    "islands": "Islands",
    "kwai tsing": "Kwai Tsing",
    # Chinese
    "沙田": "Sha Tin",
    "旺角": "Mong Kok",
    "尖沙咀": "Yau Tsim Mong",
    "油尖旺": "Yau Tsim Mong",
    "佐敦": "Yau Tsim Mong",
    "油麻地": "Yau Tsim Mong",
    "中西区": "Central/Western",
    "中西區": "Central/Western",
    "中环": "Central/Western",
    "中環": "Central/Western",
    "湾仔": "Wan Chai",
    "灣仔": "Wan Chai",
    "东区": "Eastern",
    "東區": "Eastern",
    "南区": "Southern",
    "南區": "Southern",
    "深水埗": "Sham Shui Po",
    "九龙城": "Kowloon City",
    "九龍城": "Kowloon City",
    "黄大仙": "Wong Tai Sin",
    "黃大仙": "Wong Tai Sin",
    "观塘": "Kwun Tong",
    "觀塘": "Kwun Tong",
    "荃湾": "Tsuen Wan",
    "荃灣": "Tsuen Wan",
    "屯门": "Tuen Mun",
    "屯門": "Tuen Mun",
    "元朗": "Yuen Long",
    "北区": "North",
    "北區": "North",
    "大埔": "Tai Po",
    "西贡": "Sai Kung",
    "西貢": "Sai Kung",
    "离岛": "Islands",
    "離島": "Islands",
    "葵青": "Kwai Tsing",
    "铜锣湾": "Wan Chai",
    "銅鑼灣": "Wan Chai",
}

CANONICAL_DISTRICTS = sorted(set(DISTRICT_ALIASES.values()))

# FEHD restaurant lists keep Mong Kok as its own district.
# LCSD parks store the same area under Yau Tsim Mong.
# Complementary venue records mix both labels, so Mong Kok place lookup
# also includes Yau Tsim Mong rows whose address or name is in Mong Kok.
MONG_KOK_LOCALITY_MARKERS = ("旺角", "mong kok", "mongkok")


def park_districts_for_query(district: str | None) -> list[str]:
    locality = lookup_locality(district)
    if locality:
        return list(locality["districts"])
    key = normalize_district(district) or (district or "")
    if key == "Mong Kok":
        return ["Yau Tsim Mong"]
    return [key] if key else []


def place_districts_for_query(district: str | None) -> list[str]:
    locality = lookup_locality(district)
    if locality:
        return list(locality["districts"])
    key = normalize_district(district) or (district or "")
    if key == "Mong Kok":
        return ["Mong Kok", "Yau Tsim Mong"]
    return [key] if key else []


def districts_compatible(left: str | None, right: str | None) -> bool:
    a = normalize_district(left) or (left or "")
    b = normalize_district(right) or (right or "")
    if not a or not b:
        return False
    if a == b:
        return True
    return {a, b} == {"Mong Kok", "Yau Tsim Mong"}


def mong_kok_locality_sql(alias: str = "") -> str:
    prefix = f"{alias}." if alias else ""
    checks = []
    for index, _marker in enumerate(MONG_KOK_LOCALITY_MARKERS):
        checks.append(f"IFNULL({prefix}address, '') LIKE :mk{index}")
        checks.append(f"IFNULL({prefix}name_zh, '') LIKE :mk{index}")
        checks.append(f"IFNULL({prefix}name_en, '') LIKE :mk{index}")
    locality = " OR ".join(checks)
    return (
        f"({prefix}district = 'Mong Kok' OR "
        f"({prefix}district = 'Yau Tsim Mong' AND ({locality})))"
    )


def mong_kok_locality_params() -> dict[str, str]:
    return {f"mk{index}": f"%{marker}%" for index, marker in enumerate(MONG_KOK_LOCALITY_MARKERS)}


# Neighbourhoods are not stored as districts. Records keep the parent
# 18-district label, and the neighbourhood appears in the address or name.
# 旺角 stays a restaurant district alias and is handled separately.
_LOCALITY_ROWS: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("tai_wai", "大围", ("Sha Tin",), ("大围", "大圍", "tai wai", "taiwai")),
    ("ma_on_shan", "马鞍山", ("Sha Tin",), ("马鞍山", "馬鞍山", "ma on shan")),
    ("fo_tan", "火炭", ("Sha Tin",), ("火炭", "fo tan")),
    ("tseung_kwan_o", "将军澳", ("Sai Kung",), ("将军澳", "將軍澳", "tseung kwan o")),
    ("tiu_keng_leng", "调景岭", ("Sai Kung",), ("调景岭", "調景嶺", "tiu keng leng")),
    ("hang_hau", "坑口", ("Sai Kung",), ("坑口", "hang hau")),
    ("po_lam", "宝琳", ("Sai Kung",), ("宝琳", "寶琳", "po lam")),
    ("hung_hom", "红磡", ("Kowloon City",), ("红磡", "紅磡", "hung hom")),
    ("to_kwa_wan", "土瓜湾", ("Kowloon City",), ("土瓜湾", "土瓜灣", "to kwa wan")),
    ("ho_man_tin", "何文田", ("Kowloon City",), ("何文田", "ho man tin")),
    ("kowloon_tong", "九龙塘", ("Kowloon City", "Sham Shui Po"), ("九龙塘", "九龍塘", "kowloon tong")),
    ("cheung_sha_wan", "长沙湾", ("Sham Shui Po",), ("长沙湾", "長沙灣", "cheung sha wan")),
    ("lai_chi_kok", "荔枝角", ("Sham Shui Po",), ("荔枝角", "lai chi kok")),
    ("mei_foo", "美孚", ("Sham Shui Po",), ("美孚", "mei foo")),
    ("diamond_hill", "钻石山", ("Wong Tai Sin",), ("钻石山", "鑽石山", "diamond hill")),
    ("lok_fu", "乐富", ("Wong Tai Sin",), ("乐富", "樂富", "lok fu")),
    ("ngau_tau_kok", "牛头角", ("Kwun Tong",), ("牛头角", "牛頭角", "ngau tau kok")),
    ("lam_tin", "蓝田", ("Kwun Tong",), ("蓝田", "藍田", "lam tin")),
    ("north_point", "北角", ("Eastern",), ("北角", "north point")),
    ("quarry_bay", "鲗鱼涌", ("Eastern",), ("鲗鱼涌", "鰂魚涌", "quarry bay")),
    ("tai_koo", "太古", ("Eastern",), ("太古城", "太古坊", "tai koo")),
    ("shau_kei_wan", "筲箕湾", ("Eastern",), ("筲箕湾", "筲箕灣", "shau kei wan")),
    ("chai_wan", "柴湾", ("Eastern",), ("柴湾", "柴灣", "chai wan")),
    ("tin_hau", "天后", ("Eastern",), ("天后", "tin hau")),
    ("aberdeen", "香港仔", ("Southern",), ("香港仔", "aberdeen")),
    ("ap_lei_chau", "鸭脷洲", ("Southern",), ("鸭脷洲", "鴨脷洲", "ap lei chau")),
    ("stanley", "赤柱", ("Southern",), ("赤柱", "stanley")),
    ("pok_fu_lam", "薄扶林", ("Southern",), ("薄扶林", "pok fu lam")),
    ("sheung_wan", "上环", ("Central/Western",), ("上环", "上環", "sheung wan")),
    ("sai_ying_pun", "西营盘", ("Central/Western",), ("西营盘", "西營盤", "sai ying pun")),
    ("kennedy_town", "坚尼地城", ("Central/Western",), ("坚尼地城", "堅尼地城", "kennedy town")),
    ("admiralty", "金钟", ("Central/Western", "Wan Chai"), ("金钟", "金鐘", "admiralty")),
    ("happy_valley", "跑马地", ("Wan Chai",), ("跑马地", "跑馬地", "happy valley")),
    ("tai_kok_tsui", "大角咀", ("Yau Tsim Mong",), ("大角咀", "tai kok tsui")),
    ("kwai_fong", "葵芳", ("Kwai Tsing",), ("葵芳", "kwai fong")),
    ("kwai_chung", "葵涌", ("Kwai Tsing",), ("葵涌", "kwai chung")),
    ("tsing_yi", "青衣", ("Kwai Tsing",), ("青衣", "tsing yi")),
    ("tung_chung", "东涌", ("Islands",), ("东涌", "東涌", "tung chung")),
    ("discovery_bay", "愉景湾", ("Islands",), ("愉景湾", "愉景灣", "discovery bay")),
    ("tin_shui_wai", "天水围", ("Yuen Long",), ("天水围", "天水圍", "tin shui wai")),
    ("fanling", "粉岭", ("North",), ("粉岭", "粉嶺", "fanling")),
    ("sheung_shui", "上水", ("North",), ("上水", "sheung shui")),
    ("tai_po_market", "大埔墟", ("Tai Po",), ("大埔墟", "tai po market")),
)

LOCALITY_SPECS: dict[str, dict] = {
    loc_id: {
        "id": loc_id,
        "label": label,
        "districts": districts,
        "markers": markers,
    }
    for loc_id, label, districts, markers in _LOCALITY_ROWS
}

LOCALITY_ALIASES: dict[str, str] = {}
for _loc_id, _label, _districts, _markers in _LOCALITY_ROWS:
    LOCALITY_ALIASES[_label] = _loc_id
    for _marker in _markers:
        LOCALITY_ALIASES[_marker] = _loc_id
        LOCALITY_ALIASES[_marker.lower()] = _loc_id


def lookup_locality(value: str | None) -> dict | None:
    raw = (value or "").strip()
    if not raw:
        return None
    loc_id = LOCALITY_ALIASES.get(raw) or LOCALITY_ALIASES.get(raw.lower())
    if loc_id:
        return LOCALITY_SPECS[loc_id]
    lower = raw.lower()
    hits = []
    for alias, alias_id in LOCALITY_ALIASES.items():
        if alias and (alias in raw or alias in lower):
            hits.append((len(alias), alias_id))
    if not hits:
        return None
    hits.sort(reverse=True)
    return LOCALITY_SPECS[hits[0][1]]


def detect_locality_in_text(text: str) -> dict | None:
    if not text:
        return None
    lower = text.lower()
    hits = []
    for alias, loc_id in LOCALITY_ALIASES.items():
        if alias and (alias in text or alias in lower):
            hits.append((len(alias), loc_id))
    if not hits:
        return None
    hits.sort(reverse=True)
    return LOCALITY_SPECS[hits[0][1]]


def resolve_search_area(value: str | None) -> dict:
    """Resolve a user district or neighbourhood into stored district labels."""
    locality = lookup_locality(value)
    if locality:
        return {
            "label": locality["label"],
            "districts": list(locality["districts"]),
            "markers": list(locality["markers"]),
            "locality": locality["id"],
        }
    district = normalize_district(value) or (value or "")
    return {
        "label": district,
        "districts": [district] if district else [],
        "markers": [],
        "locality": None,
    }


def marker_match_sql(markers: list[str] | tuple[str, ...], prefix: str = "") -> tuple[str, dict[str, str]]:
    column_prefix = f"{prefix}." if prefix else ""
    checks = []
    params: dict[str, str] = {}
    for index, marker in enumerate(markers):
        key = f"loc{index}"
        params[key] = f"%{marker}%"
        checks.append(f"IFNULL({column_prefix}address, '') LIKE :{key}")
        checks.append(f"IFNULL({column_prefix}name_zh, '') LIKE :{key}")
        checks.append(f"IFNULL({column_prefix}name_en, '') LIKE :{key}")
    return "(" + " OR ".join(checks) + ")", params

CUISINE_ALIASES: dict[str, str] = {
    "dim_sum": "dim_sum",
    "dim sum": "dim_sum",
    "yum cha": "dim_sum",
    "点心": "dim_sum",
    "飲茶": "dim_sum",
    "饮茶": "dim_sum",
    "粵式点心": "dim_sum",
    "粤式点心": "dim_sum",
    "cantonese": "cantonese",
    "粤菜": "cantonese",
    "粵菜": "cantonese",
    "广东菜": "cantonese",
    "chinese": "chinese",
    "中菜": "chinese",
    "中餐": "chinese",
    "french": "french",
    "法国": "french",
    "法國": "french",
    "法餐": "french",
    "spanish": "spanish",
    "西班牙": "spanish",
    "tapas": "spanish",
    "japanese": "japanese",
    "日本": "japanese",
    "日料": "japanese",
    "寿司": "japanese",
    "壽司": "japanese",
    "korean": "korean",
    "韩国": "korean",
    "韓國": "korean",
    "韩餐": "korean",
    "thai": "thai",
    "泰国": "thai",
    "泰國": "thai",
    "泰餐": "thai",
    "italian": "italian",
    "意大利": "italian",
    "pizza": "italian",
    "cafe": "cafe",
    "coffee": "cafe",
    "coffee_shop": "cafe",
    "coffeeshop": "cafe",
    "咖啡": "cafe",
    "咖啡馆": "cafe",
    "sushi": "japanese",
    "ramen": "japanese",
    "hong_kong": "cantonese",
    "cha_chan_teng": "dim_sum",
    "yum_cha": "dim_sum",
    "dumpling": "dim_sum",
    "pastry": "bakery",
    "dessert": "bakery",
    "cake": "bakery",
    "western": "western",
    "西餐": "western",
    "bakery": "bakery",
    "面包": "bakery",
    "麵包": "bakery",
    "unknown": "unknown",
}

CUISINE_LABELS: dict[str, tuple[str, str]] = {
    "dim_sum": ("点心", "Dim Sum"),
    "cantonese": ("粤菜", "Cantonese"),
    "chinese": ("中菜", "Chinese"),
    "french": ("法餐", "French"),
    "spanish": ("西班牙菜", "Spanish"),
    "japanese": ("日本菜", "Japanese"),
    "korean": ("韩国菜", "Korean"),
    "thai": ("泰国菜", "Thai"),
    "italian": ("意大利菜", "Italian"),
    "cafe": ("咖啡店", "Cafe"),
    "western": ("西餐", "Western"),
    "bakery": ("烘焙", "Bakery"),
    "unknown": ("未标注", "Unknown"),
}

# Keyword heuristics for cuisine enrichment from shop names.
CUISINE_NAME_HINTS: list[tuple[str, str, float]] = [
    ("dim sum", "dim_sum", 0.8),
    ("yum cha", "dim_sum", 0.8),
    ("tea house", "dim_sum", 0.7),
    ("tea restaurant", "dim_sum", 0.65),
    ("点心", "dim_sum", 0.85),
    ("飲茶", "dim_sum", 0.85),
    ("饮茶", "dim_sum", 0.85),
    ("茶楼", "dim_sum", 0.75),
    ("茶樓", "dim_sum", 0.75),
    ("茶餐廳", "dim_sum", 0.7),
    ("茶餐厅", "dim_sum", 0.7),
    ("茶餐室", "dim_sum", 0.7),
    ("酒樓", "cantonese", 0.65),
    ("酒楼", "cantonese", 0.65),
    ("cantonese", "cantonese", 0.75),
    ("粤", "cantonese", 0.65),
    ("粵", "cantonese", 0.65),
    ("french", "french", 0.8),
    ("法式", "french", 0.75),
    ("bistro", "western", 0.55),
    ("japanese", "japanese", 0.8),
    ("sushi", "japanese", 0.8),
    ("ramen", "japanese", 0.75),
    ("日本", "japanese", 0.75),
    ("寿司", "japanese", 0.8),
    ("壽司", "japanese", 0.8),
    ("拉面", "japanese", 0.7),
    ("拉麵", "japanese", 0.7),
    ("korean", "korean", 0.8),
    ("韩国", "korean", 0.75),
    ("韓國", "korean", 0.75),
    ("thai", "thai", 0.8),
    ("泰国", "thai", 0.75),
    ("泰國", "thai", 0.75),
    ("italian", "italian", 0.8),
    ("pizza", "italian", 0.75),
    ("pasta", "italian", 0.7),
    ("意大利", "italian", 0.75),
    ("coffee shop", "cafe", 0.85),
    ("cafe", "cafe", 0.7),
    ("coffee", "cafe", 0.75),
    ("arabica", "cafe", 0.85),
    ("starbucks", "cafe", 0.9),
    ("咖啡", "cafe", 0.8),
    ("bakery", "bakery", 0.8),
    ("面包", "bakery", 0.75),
    ("麵包", "bakery", 0.75),
    ("hot pot", "chinese", 0.7),
    ("火锅", "chinese", 0.75),
    ("火鍋", "chinese", 0.75),
    ("bbq", "chinese", 0.55),
    ("restaurant", "chinese", 0.35),
]


def normalize_district(value: str | None) -> str | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    key = raw.lower()
    if key in DISTRICT_ALIASES:
        return DISTRICT_ALIASES[key]
    if raw in DISTRICT_ALIASES:
        return DISTRICT_ALIASES[raw]
    # substring match for Chinese / mixed utterances
    for alias, canonical in DISTRICT_ALIASES.items():
        if alias in raw or alias in key:
            return canonical
    # already canonical?
    for canonical in CANONICAL_DISTRICTS:
        if raw.lower() == canonical.lower():
            return canonical
    return raw


def normalize_cuisine(value: str | None) -> str | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    key = raw.lower()
    if key in CUISINE_ALIASES:
        return CUISINE_ALIASES[key]
    if raw in CUISINE_ALIASES:
        return CUISINE_ALIASES[raw]
    for alias, code in CUISINE_ALIASES.items():
        if alias in raw or alias in key:
            return code
    return key.replace(" ", "_")


def cuisine_label_zh(code: str | None) -> str:
    if not code:
        return "该菜系"
    return CUISINE_LABELS.get(code, (code, code))[0]


def detect_cuisine_in_text(text: str) -> str | None:
    """Return a cuisine code if the user explicitly names a food type.

    Skip aliases that collide with district names (e.g. English "western").
    """
    if not text:
        return None
    lower = text.lower()
    items = sorted(
        (
            (alias, code)
            for alias, code in CUISINE_ALIASES.items()
            if code != "unknown" and alias not in DISTRICT_ALIASES
        ),
        key=lambda kv: len(kv[0]),
        reverse=True,
    )
    for alias, code in items:
        if alias in text or alias in lower:
            return code
    return None


def infer_cuisine_from_name(name_en: str, name_zh: str) -> tuple[str, float]:
    blob = f"{name_en or ''} {name_zh or ''}".strip()
    if not blob:
        return "unknown", 0.1
    lower = blob.lower()
    best_code = "unknown"
    best_score = 0.1
    for needle, code, score in CUISINE_NAME_HINTS:
        if needle.lower() in lower or needle in blob:
            if score > best_score:
                best_code, best_score = code, score
    return best_code, best_score


def detect_district_in_text(text: str) -> str | None:
    """Find first district or neighbourhood mentioned in free text."""
    if not text:
        return None
    locality = detect_locality_in_text(text)
    if locality:
        return locality["label"]
    # Prefer longer Chinese aliases first
    items = sorted(DISTRICT_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True)
    lower = text.lower()
    for alias, canonical in items:
        if alias in text or alias in lower:
            return canonical
    return None
