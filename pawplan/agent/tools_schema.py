from pawplan.tools.search_limits import MAX_RESULTS
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": (
                "Search curated PawPlan knowledge documents about pet care, "
                "Hong Kong city rules, and permitted-restaurant policies. "
                "Use this for how/why/can-I questions that need sourced answers."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Natural-language knowledge query",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 5,
                    },
                },
                "required": ["query", "limit"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_parks",
            "description": (
                "Search LCSD pet gardens (dedicated dog/pet parks) and "
                "Inclusive Parks for Pets by district. Unfiltered searches also include unconfirmed GoPaw listings."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "district": {
                        "type": "string",
                        "description": "Hong Kong district, e.g. Sha Tin, Wan Chai",
                    },
                    "park_type": {
                        "type": "string",
                        "description": "Optional: pet_garden, inclusive_park or community_park",
                    },
                    "require_dog_latrine": {
                        "type": "boolean",
                        "description": "If true, only return parks marked with dog latrine",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_RESULTS,
                    },
                },
                "required": ["district"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_places",
            "description": (
                "Search complementary pet-friendly places by district: "
                "pet-friendly malls, veterinary clinics/hospitals, and groomers. "
                "Data comes from the GoPaw directory (authorized student fetch), "
                "not an official government list. Use for mall / clinic / groomer "
                "requests; keep restaurants on search_restaurants and parks on search_parks."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "district": {
                        "type": "string",
                        "description": "Hong Kong district, e.g. Sha Tin, Wan Chai",
                    },
                    "place_type": {
                        "type": "string",
                        "description": (
                            "Optional: mall, clinic/vet, or groomer. "
                            "Omit to return mixed complementary places."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 5,
                    },
                },
                "required": ["district", "limit"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_restaurants",
            "description": (
                "Search FEHD dog-permitted food premises by district. "
                "Pass cuisine only when the user names a food type (点心/咖啡/菜系). "
                "Cuisine matches are complementary OSM/human-review labels, not official FEHD cuisine. "
                "If cuisine_confirmed is false, do not list unmatched venues as recommendations."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "district": {
                        "type": "string",
                        "description": "Hong Kong district, e.g. Sha Tin, Mong Kok",
                    },
                    "cuisine": {
                        "type": "string",
                        "description": (
                            "Optional food type, e.g. dim_sum, cafe, japanese, french. "
                            "Omit for permission-only search."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_RESULTS,
                    },
                },
                "required": ["district"],
                "additionalProperties": False,
            },
        },
    },
]

# Shared registry tools: IDs in these results are identical to Map place_id.
TOOLS.extend([
    {"type": "function", "function": {
        "name": "find_nearby",
        "description": "Search by straight-line distance from a known place ID. Report building estimates and inclusive park alternatives explicitly.",
        "parameters": {"type": "object", "properties": {
            "center_id": {"type": "string"},
            "category": {"type": "string", "enum": ["parks", "restaurants", "vets", "groomers", "malls"]},
            "radius_km": {"type": "number", "exclusiveMinimum": 0, "maximum": 100},
            "query": {"type": "string", "description": "Requested service, park type and facilities, without the origin."},
            "district": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20}
        }, "required": ["center_id", "category"], "additionalProperties": False}}},

    {"type": "function", "function": {
        "name": "get_place", "description": "Retrieve one selected venue by the shared place_id. No inferred mall/restaurant relationships.",
        "parameters": {"type": "object", "properties": {"place_id": {"type": "string"}}, "required": ["place_id"], "additionalProperties": False}}},
    {"type": "function", "function": {
        "name": "mall_restaurants", "description": "Only verified dog-permitted branches inside this mall. Empty means insufficient evidence.",
        "parameters": {"type": "object", "properties": {"mall_id": {"type": "string"}}, "required": ["mall_id"], "additionalProperties": False}}},
    {"type": "function", "function": {
        "name": "find_places", "description": "Search by name, address or activity. For proximity supply center_id and radius_km; no approximate coordinates. Same-name branches remain separate candidates. Empty results mean insufficient data.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "center_id": {"type": "string"}, "radius_km": {"type": "number", "exclusiveMinimum": 0, "maximum": 100}, "category": {"type": "string"}, "district": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, "required": ["query"], "additionalProperties": False}}}
])
