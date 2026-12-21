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
                "Inclusive Parks for Pets by district. "
                "Returns up to limit rows plus total for the full match."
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
                        "description": "Optional: pet_garden or inclusive_park",
                    },
                    "require_dog_latrine": {
                        "type": "boolean",
                        "description": "If true, only return parks marked with dog latrine",
                    },
                    "open_at": {
                        "type": "string",
                        "description": "Optional visit time such as 22:00 or 10 pm; unparsed hours are excluded",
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
            "name": "search_places",
            "description": (
                "Search complementary pet-friendly places by district: "
                "pet-friendly malls, veterinary clinics/hospitals, and groomers. "
                "Data comes from the GoPaw directory (authorized student fetch), "
                "not an official government list. Use for mall / clinic / groomer "
                "requests; keep restaurants on search_restaurants and parks on search_parks. "
                "Returns up to limit rows plus total for the full match."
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
                "Returns up to limit rows plus total for the full district match. "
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
            "name": "search_places_by_name",
            "description": (
                "Find places by Chinese or English name across restaurants, parks, "
                "malls, clinics and groomers. Use this when the user names a venue "
                "and no district is given. If several branches match, return all candidates."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "User text containing a place name, e.g. 2+2 Cafe & Bar",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 12,
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_place",
            "description": "Look up one place by unified place_id selected on the map.",
            "parameters": {
                "type": "object",
                "properties": {
                    "place_id": {"type": "string", "description": "Unified place id, e.g. restaurant:fehd_..."},
                },
                "required": ["place_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_nearby",
            "description": "Search nearby parks, restaurants, clinics, groomers or malls around a selected place.",
            "parameters": {
                "type": "object",
                "properties": {
                    "place_id": {"type": "string"},
                    "category": {"type": "string", "description": "parks, restaurants, vets, groomers or malls"},
                    "radius_km": {"type": "number"},
                    "park_type": {"type": "string", "description": "Optional pet_garden or inclusive_park"},
                    "require_dog_latrine": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 8},
                },
                "required": ["place_id", "category"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_directions",
            "description": "Build a navigation link to a selected place.",
            "parameters": {
                "type": "object",
                "properties": {
                    "place_id": {"type": "string"},
                    "origin": {"type": "string", "description": "Optional start point, e.g. Sha Tin Station"},
                },
                "required": ["place_id"],
                "additionalProperties": False,
            },
        },
    },
]
