"""Pre-midterm Map/Agent integration scenarios."""

from __future__ import annotations

import os
import unittest

from fastapi.testclient import TestClient

os.environ["PAWPLAN_FORCE_DEV"] = "1"

from pawplan.api.main import app  # noqa: E402
from pawplan.database.db import get_connection, init_database  # noqa: E402
from pawplan.tools.nearby import haversine_km, search_nearby  # noqa: E402
from pawplan.tools.place_catalog import get_place  # noqa: E402


class MapAgentIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["PAWPLAN_FORCE_DEV"] = "1"
        init_database()
        cls.client = TestClient(app)
        conn = get_connection()
        try:
            cls.restaurant = conn.execute(
                """
                SELECT restaurant_id, name_zh, name_en, district, address, latitude, longitude
                FROM restaurants
                WHERE district = 'Sha Tin' AND dog_permission = 1
                ORDER BY name_en
                LIMIT 1
                """
            ).fetchone()
            cls.park = conn.execute(
                """
                SELECT park_id, name_zh, district, latitude, longitude
                FROM parks
                WHERE district = 'Sha Tin'
                LIMIT 1
                """
            ).fetchone()
            cls.mall = conn.execute(
                "SELECT place_id, name_en, district FROM places WHERE place_type = 'mall' LIMIT 1"
            ).fetchone()
            cls.vet = conn.execute(
                "SELECT place_id FROM places WHERE place_type = 'vet' LIMIT 1"
            ).fetchone()
            cls.groomer = conn.execute(
                "SELECT place_id FROM places WHERE place_type = 'groomer' LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        cls.restaurant_place_id = f"restaurant:{cls.restaurant['restaurant_id']}"
        cls.park_place_id = f"park:{cls.park['park_id']}"

    def test_consistency_ten_places_across_categories(self):
        samples = []
        conn = get_connection()
        try:
            samples.extend(
                f"restaurant:{r[0]}"
                for r in conn.execute(
                    "SELECT restaurant_id FROM restaurants WHERE dog_permission = 1 LIMIT 3"
                )
            )
            samples.extend(
                f"park:{r[0]}"
                for r in conn.execute("SELECT park_id FROM parks LIMIT 3")
            )
            samples.extend(
                r[0]
                for r in conn.execute(
                    "SELECT place_id FROM places WHERE place_type = 'mall' LIMIT 2"
                )
            )
            samples.extend(
                r[0] for r in conn.execute("SELECT place_id FROM places WHERE place_type = 'vet' LIMIT 1")
            )
            samples.extend(
                r[0]
                for r in conn.execute(
                    "SELECT place_id FROM places WHERE place_type = 'groomer' LIMIT 1"
                )
            )
        finally:
            conn.close()
        self.assertGreaterEqual(len(samples), 10)
        map_points = self.client.get("/api/explore/map", params={"category": "all", "limit": 800}).json()["points"]
        map_by_place = {p.get("place_id") or p.get("id"): p for p in map_points}
        for place_id in samples[:10]:
            catalog = get_place(place_id)
            self.assertIsNotNone(catalog, place_id)
            api = self.client.get(f"/api/place/{place_id}")
            self.assertEqual(api.status_code, 200, place_id)
            payload = api.json()
            self.assertEqual(payload["place_id"], catalog["place_id"])
            self.assertEqual(payload["name_en"], catalog["name_en"])
            self.assertEqual(payload["district"], catalog["district"])
            self.assertEqual(payload["address"], catalog["address"])
            self.assertIsNotNone(payload["latitude"])
            self.assertIsNotNone(payload["longitude"])
            if place_id in map_by_place:
                point = map_by_place[place_id]
                self.assertEqual(point.get("district"), catalog["district"])
                self.assertAlmostEqual(float(point["latitude"]), float(catalog["latitude"]), places=5)
                self.assertAlmostEqual(float(point["longitude"]), float(catalog["longitude"]), places=5)
            asked = self.client.post(
                "/api/chat",
                json={"message": "这家的规则是什么？", "place_id": place_id},
            )
            self.assertEqual(asked.status_code, 200, place_id)
            self.assertEqual(asked.json()["selected_place"]["place_id"], catalog["place_id"])

    def test_map_to_agent_keeps_place_context(self):
        res = self.client.post(
            "/api/chat",
            json={
                "message": "这家餐厅允许大型犬进入吗？",
                "place_id": self.restaurant_place_id,
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("大型犬", data["reply"])
        self.assertTrue("不足" in data["reply"] or "不能" in data["reply"] or "无法确认" in data["reply"])
        self.assertEqual(data["selected_place"]["place_id"], self.restaurant_place_id)
        self.assertTrue(any(t["tool"] == "get_place" for t in data["tool_trace"]))

    def test_followup_nearby_uses_selected_place(self):
        res = self.client.post(
            "/api/chat",
            json={
                "message": "这家餐厅附近有什么狗公园？",
                "place_id": self.restaurant_place_id,
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(any(t["tool"] == "search_nearby" for t in data["tool_trace"]))
        self.assertGreaterEqual(len(data["places"]), 1)
        self.assertEqual(data["places"][0]["place_id"], self.restaurant_place_id)
        nearby_parks = [p for p in data["places"][1:] if p.get("category") == "parks"]
        pet_gardens = [p for p in nearby_parks if p.get("place_type") == "pet_garden"]
        inclusive = [p for p in nearby_parks if p.get("place_type") == "inclusive_park"]
        if pet_gardens:
            self.assertTrue(all(p.get("place_type") == "pet_garden" for p in pet_gardens))
        if inclusive:
            self.assertIn("共享公园", data["reply"])
            self.assertIn("不是宠物公园", data["reply"])
        if get_place(self.restaurant_place_id).get("precision") == "district_centroid":
            self.assertNotRegex(data["reply"], r"\d+\.\d+\s*km")

    def test_agent_results_include_place_ids_and_coordinates(self):
        res = self.client.post("/api/chat", json={"message": "沙田有没有获准让狗进入的食肆？"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertGreater(len(data["places"]), 0)
        for place in data["places"]:
            self.assertTrue(place.get("place_id"))
            self.assertIsNotNone(place.get("latitude"))
            self.assertIsNotNone(place.get("longitude"))

    def test_show_all_ids_resolve(self):
        chat = self.client.post("/api/chat", json={"message": "沙田有没有宠物公园？"}).json()
        ids = ",".join(p["place_id"] for p in chat["places"])
        res = self.client.get("/api/places/by-ids", params={"ids": ids})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["count"], len(chat["places"]))

    def test_nearby_distance_and_empty_case(self):
        origin = get_place(self.restaurant_place_id)
        nearby = search_nearby(self.restaurant_place_id, "parks", radius_km=5, limit=5)
        if origin.get("precision") == "district_centroid":
            self.assertEqual(nearby["distance_type"], "same_district")
            for row in nearby["places"]:
                self.assertIsNone(row.get("distance_km"))
                self.assertEqual(row["category"], "parks")
                self.assertEqual(row.get("district"), origin.get("district"))
        else:
            self.assertEqual(nearby["distance_type"], "straight_line")
            used_radius = nearby.get("used_radius_km") or 5
            for row in nearby["places"]:
                expected = haversine_km(
                    origin["latitude"], origin["longitude"], row["latitude"], row["longitude"]
                )
                self.assertAlmostEqual(row["distance_km"], round(expected, 2), places=2)
                self.assertEqual(row["category"], "parks")
                self.assertLessEqual(row["distance_km"], used_radius)
                self.assertEqual(row.get("precision"), "geocoded")
        empty = search_nearby(
            "restaurant:fehd_2297808376",
            "parks",
            radius_km=0.3,
            limit=5,
            park_type="pet_garden",
        )
        self.assertEqual(empty["count"], 0)
        self.assertEqual(empty["places"], [])
        self.assertIsNone(empty.get("expanded_from_km"))

    def test_directions_ok_and_missing_place(self):
        ok = self.client.get("/api/directions", params={"place_id": self.restaurant_place_id, "origin": "沙田站"})
        self.assertEqual(ok.status_code, 200)
        self.assertIn("google.com/maps/dir", ok.json()["directions_url"])
        self.assertIn("沙田站", ok.json()["origin"])
        missing = self.client.get("/api/directions", params={"place_id": "restaurant:does-not-exist"})
        self.assertEqual(missing.status_code, 400)

    def test_missing_cuisine_district_asks_clarification(self):
        res = self.client.post("/api/chat", json={"message": "有没有宠物友好的法国菜？"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["tool_trace"], [])
        self.assertIn("地区", data["reply"])

    def test_deictic_without_selection_asks_to_choose_place(self):
        res = self.client.post("/api/chat", json={"message": "这家餐厅附近有没有狗公园？"})
        self.assertEqual(res.status_code, 200)
        self.assertIn("地图", data := res.json()["reply"])
        self.assertTrue("选择" in data or "选" in data)

    def test_switch_place_updates_context(self):
        first = self.client.post(
            "/api/chat",
            json={"message": "这家的规则是什么？", "place_id": self.restaurant_place_id},
        ).json()
        second = self.client.post(
            "/api/chat",
            json={"message": "这家的规则是什么？", "place_id": self.park_place_id},
        ).json()
        self.assertEqual(first["selected_place"]["place_id"], self.restaurant_place_id)
        self.assertEqual(second["selected_place"]["place_id"], self.park_place_id)
        self.assertNotEqual(first["selected_place"]["place_id"], second["selected_place"]["place_id"])

    def test_consecutive_followups_keep_same_place(self):
        first = self.client.post(
            "/api/chat",
            json={"message": "这家餐厅允许大型犬进入吗？", "place_id": self.restaurant_place_id},
        ).json()
        second = self.client.post(
            "/api/chat",
            json={
                "message": "这家的开放时间是什么？",
                "place_id": first["selected_place"]["place_id"],
            },
        ).json()
        self.assertEqual(second["selected_place"]["place_id"], self.restaurant_place_id)
        self.assertIn("时间", second["reply"])

    def test_nearby_vets_are_clinics(self):
        nearby = search_nearby(self.restaurant_place_id, "vets", radius_km=8, limit=5)
        for row in nearby["places"]:
            self.assertEqual(row["category"], "vets")

    def test_mall_internal_restaurants_not_inferred(self):
        mall_id = self.mall["place_id"]
        res = self.client.post(
            "/api/chat",
            json={"message": "这间商场有什么宠物友善餐厅？", "place_id": mall_id},
        )
        self.assertEqual(res.status_code, 200)
        reply = res.json()["reply"]
        self.assertIn("不足", reply)
        self.assertIn("商场", reply)

    def test_missing_place_returns_404(self):
        res = self.client.get("/api/place/restaurant:does-not-exist")
        self.assertEqual(res.status_code, 404)

    def test_directions_redirect_opens_google_maps(self):
        res = self.client.get(
            "/api/directions",
            params={"place_id": self.restaurant_place_id, "redirect": 1},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 307)
        self.assertIn("google.com/maps/dir", res.headers.get("location", ""))

    def test_english_pet_park_query_routes_to_parks(self):
        res = self.client.post("/api/chat", json={"message": "Is there a pet park in Sha Tin?"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(any(t["tool"] == "search_parks" for t in data["tool_trace"]))
        self.assertNotIn("请先在地图上选择", data["reply"])
        self.assertGreater(len(data["places"]), 0)

    def test_nearby_latrine_english_uses_selected_place(self):
        res = self.client.post(
            "/api/chat",
            json={
                "message": "Which nearby pet park has a dog latrine?",
                "place_id": self.restaurant_place_id,
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(any(t["tool"] == "search_nearby" for t in data["tool_trace"]))
        self.assertNotIn("中暑", data["reply"])
        self.assertIn("狗厕", data["reply"])

    def test_cuisine_followup_returns_place_cards(self):
        first = self.client.post(
            "/api/chat",
            json={"message": "我需要找一间沙田附近的宠物友好点心店。"},
        ).json()
        follow = self.client.post(
            "/api/chat",
            json={
                "message": "1",
                "history": [
                    {"role": "user", "content": "我需要找一间沙田附近的宠物友好点心店。"},
                    {"role": "assistant", "content": first["reply"]},
                ],
            },
        )
        self.assertEqual(follow.status_code, 200)
        data = follow.json()
        self.assertEqual(data["mode"], "followup")
        self.assertGreater(len(data["places"]), 0)
        self.assertTrue(all(p.get("place_id") for p in data["places"]))

    def test_restaurant_map_covers_more_than_400(self):
        data = self.client.get(
            "/api/explore/map",
            params={"category": "restaurants", "limit": 2500},
        ).json()
        self.assertGreater(data["count"], 400)

    def test_demo_restaurant_nearby_dog_parks_expand_radius(self):
        place_id = "restaurant:fehd_2297808376"
        res = self.client.post(
            "/api/chat",
            json={"message": "这家餐厅附近有什么狗公园？", "place_id": place_id},
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        parks = [p for p in data["places"] if p.get("category") == "parks"]
        self.assertGreaterEqual(len(parks), 1)
        self.assertEqual(data["places"][0]["place_id"], place_id)
        self.assertIn("直线距离", data["reply"])
        nearby = search_nearby(place_id, "parks", radius_km=3, limit=5, park_type="pet_garden")
        if nearby.get("expanded_from_km") is not None:
            self.assertIn("放宽", data["reply"])
            self.assertEqual(nearby["expanded_from_km"], 3.0)
            self.assertGreaterEqual(nearby["used_radius_km"], 5.0)
        self.assertTrue(any(p.get("place_type") == "pet_garden" for p in parks))

    def test_demo_restaurant_nearby_vets_have_unique_names(self):
        from pawplan.sources import compact

        nearby = search_nearby("restaurant:fehd_2297808376", "vets", radius_km=3, limit=5)
        names = [compact(row.get("name_zh") or row.get("name_en") or row.get("name")) for row in nearby["places"]]
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(names), 1)
        res = self.client.post(
            "/api/chat",
            json={"message": "附近有没有兽医诊所？", "place_id": "restaurant:fehd_2297808376"},
        )
        self.assertEqual(res.status_code, 200)
        chat_names = [
            compact(p.get("name_zh") or p.get("name_en") or p.get("name"))
            for p in res.json()["places"][1:]
        ]
        self.assertEqual(len(chat_names), len(set(chat_names)))

    def test_suspicious_coordinates_are_not_precise_nearby_hits(self):
        suspicious = get_place("petcircle_grm-140")
        self.assertIsNotNone(suspicious)
        self.assertEqual(suspicious["precision"], "suspicious")
        self.assertIn("坐标待核实", suspicious.get("coord_note") or "")
        conn = get_connection()
        try:
            raw = conn.execute(
                "SELECT latitude, longitude FROM places WHERE place_id = ?",
                ("petcircle_grm-140",),
            ).fetchone()
        finally:
            conn.close()
        self.assertAlmostEqual(float(suspicious["latitude"]), float(raw["latitude"]), places=6)
        self.assertAlmostEqual(float(suspicious["longitude"]), float(raw["longitude"]), places=6)

        conn = get_connection()
        try:
            conn_origin = conn.execute(
                """
                SELECT restaurant_id FROM restaurants
                WHERE district IN ('Central/Western', 'Yau Tsim Mong', 'Sham Shui Po')
                  AND dog_permission = 1
                  AND latitude IS NOT NULL
                LIMIT 1
                """
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(conn_origin)
        origin_id = f"restaurant:{conn_origin['restaurant_id']}"
        nearby = search_nearby(origin_id, "groomers", radius_km=8, limit=8)
        hit_ids = {row["place_id"] for row in nearby["places"]}
        self.assertNotIn("petcircle_grm-140", hit_ids)
        for row in nearby["places"]:
            self.assertEqual(row.get("precision"), "geocoded")
            self.assertIsNotNone(row.get("distance_km"))

    def test_name_query_without_place_id_finds_demo_restaurant(self):
        res = self.client.post(
            "/api/chat",
            json={"message": "2+2 Cafe & Bar 允许大型犬进入吗？"},
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertNotIn("请告诉我地区", data["reply"])
        self.assertNotIn("请先告诉我地区", data["reply"])
        place_ids = {p.get("place_id") for p in data.get("places") or []}
        selected_id = (data.get("selected_place") or {}).get("place_id")
        self.assertTrue(
            selected_id == "restaurant:fehd_2297808376"
            or "restaurant:fehd_2297808376" in place_ids
        )
        self.assertIn("大型犬", data["reply"])

    def test_same_name_branches_return_multiple_candidates(self):
        res = self.client.post("/api/chat", json={"message": "深仔記"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        place_ids = [p.get("place_id") for p in data.get("places") or []]
        self.assertGreaterEqual(len(place_ids), 2)
        self.assertIn("地区", data["reply"])
        self.assertIn("地址", data["reply"])
        districts = {p.get("district") for p in data.get("places") or []}
        self.assertGreaterEqual(len(districts), 2)

    def test_nearby_cards_include_reason(self):
        res = self.client.post(
            "/api/chat",
            json={
                "message": "这家餐厅附近有什么狗公园？",
                "place_id": "restaurant:fehd_2297808376",
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        nearby = [p for p in data.get("places") or [] if p.get("distance_km") is not None]
        self.assertGreaterEqual(len(nearby), 1)
        for card in nearby:
            self.assertTrue(card.get("reason"))
            self.assertTrue(card.get("category_label"))
            self.assertIn("直线", card["reason"])
        self.assertEqual(data.get("map_mode"), "nearby")

    def test_english_sentences_do_not_trigger_short_name_search(self):
        from pawplan.tools.place_name_search import search_places_by_name

        sentences = (
            "Is there a unique rule for dogs?",
            "Any question about dogs",
            "Dozy dog rules",
        )
        for sentence in sentences:
            found = search_places_by_name(sentence)
            self.assertEqual(found["match"], "none", sentence)
            self.assertEqual(found["places"], [])
            res = self.client.post("/api/chat", json={"message": sentence})
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertFalse(any(t.get("tool") == "search_places_by_name" for t in data.get("tool_trace") or []))
            self.assertNotIn("QUE", data["reply"])
            self.assertNotIn("DOZY", data["reply"])
            place_ids = {p.get("place_id") for p in data.get("places") or []}
            self.assertNotIn("restaurant:fehd_2217803508", place_ids)
            self.assertNotIn("restaurant:fehd_3111804631", place_ids)
            self.assertFalse(place_ids)

    def test_partial_name_nearby_without_place_id(self):
        res = self.client.post("/api/chat", json={"message": "2+2 cafe 附近有什么狗公园"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertNotIn("请告诉我地区", data["reply"])
        self.assertNotIn("请先告诉我地区", data["reply"])
        place_ids = [p.get("place_id") for p in data.get("places") or []]
        self.assertIn("restaurant:fehd_2297808376", place_ids)
        self.assertTrue(any(str(pid).startswith("park:") for pid in place_ids))
        self.assertTrue(any(t.get("tool") == "search_nearby" for t in data.get("tool_trace") or []))

    def test_apm_duplicate_mall_is_listed_once(self):
        res = self.client.post("/api/chat", json={"message": "apm 可以带狗吗"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        place_ids = [p.get("place_id") for p in data.get("places") or []]
        apm_ids = [pid for pid in place_ids if pid in {"mall_official_apm", "dogdog_mall_apm"}]
        self.assertEqual(apm_ids, ["mall_official_apm"])
        selected = data.get("selected_place") or {}
        self.assertEqual(selected.get("place_id"), "mall_official_apm")
        from pawplan.tools.place_name_search import search_places_by_name
        found = search_places_by_name("apm 可以带狗吗")
        self.assertEqual(found["places"][0]["place_id"], "mall_official_apm")
        self.assertIn("dogdog_mall_apm", found["places"][0].get("merged_place_ids") or [])

    def test_missed_suspicious_parks_are_not_precise_nearby_hits(self):
        missed = {
            "park:lcsd_pg_bTjyIt9i9z": (22.33833333333333, 114.2075),
            "park:lcsd_pg_060": (22.281944444444445, 114.13055555555555),
            "park:lcsd_pg_058": (22.281944444444445, 114.13055555555555),
            "park:lcsd_pg_25dad7c2038f": (22.30734, 114.16899),
            "park:lcsd_pg_p1YzFFa3oO": (22.312222, 114.171944),
        }
        counterparts = (
            "park:lcsd_ipp_054",
            "park:lcsd_ipp_158",
            "park:lcsd_ipp_111",
        )
        conn = get_connection()
        try:
            for place_id in counterparts:
                card = get_place(place_id)
                self.assertIsNotNone(card, place_id)
                self.assertEqual(card["precision"], "geocoded", place_id)
            tai_wai = conn.execute(
                """
                SELECT park_id FROM parks
                WHERE name_zh LIKE '%大窩口道遊樂場%' AND park_type = 'inclusive_park'
                """
            ).fetchone()
            self.assertIsNotNone(tai_wai)
            counterpart = get_place(f"park:{tai_wai['park_id']}")
            self.assertEqual(counterpart["precision"], "geocoded")

            demo_nearby = search_nearby("restaurant:fehd_2297808376", "parks", radius_km=8, limit=100)
            demo_ids = {row["place_id"] for row in demo_nearby.get("places") or []}
            demo_ids.update(row["place_id"] for row in demo_nearby.get("inclusive_parks") or [])
            self.assertNotIn("park:lcsd_pg_bTjyIt9i9z", demo_ids)

            for place_id, (lat, lon) in missed.items():
                card = get_place(place_id)
                self.assertIsNotNone(card)
                self.assertEqual(card["precision"], "suspicious")
                raw = conn.execute(
                    "SELECT latitude, longitude FROM parks WHERE park_id = ?",
                    (place_id.split(":", 1)[1],),
                ).fetchone()
                self.assertAlmostEqual(float(raw["latitude"]), lat, places=5)
                self.assertAlmostEqual(float(raw["longitude"]), lon, places=5)
                self.assertAlmostEqual(float(card["latitude"]), float(raw["latitude"]), places=6)
                self.assertAlmostEqual(float(card["longitude"]), float(raw["longitude"]), places=6)
                origin = conn.execute(
                    """
                    SELECT restaurant_id, latitude, longitude
                    FROM restaurants
                    WHERE dog_permission = 1
                      AND latitude IS NOT NULL
                      AND longitude IS NOT NULL
                    ORDER BY restaurant_id
                    """
                ).fetchall()
                nearby_origin = None
                for row in origin:
                    if haversine_km(lat, lon, float(row["latitude"]), float(row["longitude"])) <= 5:
                        nearby_origin = f"restaurant:{row['restaurant_id']}"
                        break
                self.assertIsNotNone(nearby_origin, place_id)
                nearby = search_nearby(nearby_origin, "parks", radius_km=8, limit=100)
                hit_ids = {row["place_id"] for row in nearby.get("places") or []}
                hit_ids.update(row["place_id"] for row in nearby.get("inclusive_parks") or [])
                fallback = nearby.get("nearest_fallback") or {}
                if fallback.get("place_id"):
                    hit_ids.add(fallback["place_id"])
                self.assertNotIn(place_id, hit_ids)
                for row in nearby.get("places") or []:
                    self.assertEqual(row.get("precision"), "geocoded")
        finally:
            conn.close()

    def test_generic_questions_are_not_treated_as_shop_names(self):
        from pawplan.tools.place_name_search import search_places_by_name

        questions = (
            "附近有什么咖啡店",
            "有什么咖啡店",
            "咖啡店附近有什么狗公园",
            "日本料理",
            "附近有什么日本料理",
            "日本料理可以带狗吗",
        )
        for question in questions:
            found = search_places_by_name(question)
            self.assertEqual(found["match"], "none", question)
            res = self.client.post("/api/chat", json={"message": question})
            self.assertEqual(res.status_code, 200)
            data = res.json()
            names = " ".join((p.get("name") or "") for p in data.get("places") or [])
            self.assertNotIn("蘭香閣咖啡店", data["reply"])
            self.assertNotIn("八海山居酒屋日本料理", data["reply"])
            self.assertNotIn("蘭香閣咖啡店", names)
            self.assertNotIn("八海山居酒屋日本料理", names)
            self.assertFalse(any(t.get("tool") == "search_nearby" for t in data.get("tool_trace") or []))

    def test_short_english_place_questions_still_resolve(self):
        from pawplan.tools.place_name_search import search_places_by_name

        bare = {
            "apm": "mall_official_apm",
            "MOKO": "dogdog_mall_moko",
            "K11": "mall_official_k11_musea",
            "D2 Place": "dogdog_mall_d2-place",
        }
        for query, place_id in bare.items():
            found = search_places_by_name(query)
            ids = {p.get("place_id") for p in found.get("places") or []}
            self.assertIn(place_id, ids, query)
        self.assertEqual(search_places_by_name("QUE")["match"], "multiple")
        self.assertEqual(search_places_by_name("DOZY")["match"], "multiple")

        questions = {
            "Is apm dog friendly?": "mall_official_apm",
            "Does apm allow dogs?": "mall_official_apm",
            "Tell me about apm": "mall_official_apm",
            "What is apm?": "mall_official_apm",
            "apm mall": "mall_official_apm",
            "Is MOKO dog friendly?": "dogdog_mall_moko",
            "Where is MOKO?": "dogdog_mall_moko",
            "MOKO dog policy": "dogdog_mall_moko",
        }
        for query, place_id in questions.items():
            found = search_places_by_name(query)
            ids = {p.get("place_id") for p in found.get("places") or []}
            self.assertIn(place_id, ids, query)
            res = self.client.post("/api/chat", json={"message": query})
            self.assertEqual(res.status_code, 200)
            data = res.json()
            chat_ids = {p.get("place_id") for p in data.get("places") or []}
            selected = (data.get("selected_place") or {}).get("place_id")
            self.assertTrue(place_id in chat_ids or selected == place_id, query)

        que = search_places_by_name("Is QUE open?")
        self.assertGreaterEqual(que["count"], 2)
        dozy = search_places_by_name("Is Dozy dog friendly?")
        self.assertGreaterEqual(dozy["count"], 2)

        for sentence in (
            "Can I chill with my dog?",
            "What is still allowed for dogs?",
            "Can I match a park?",
            "Does bound require a leash?",
        ):
            self.assertEqual(search_places_by_name(sentence)["match"], "none", sentence)

        english_nearby = search_places_by_name("What dog parks are near 2+2 cafe?")
        self.assertEqual(english_nearby["places"][0]["place_id"], "restaurant:fehd_2297808376")
        chat = self.client.post("/api/chat", json={"message": "What dog parks are near 2+2 cafe?"}).json()
        self.assertTrue(any(t.get("tool") == "search_nearby" for t in chat.get("tool_trace") or []))
        self.assertEqual((chat.get("selected_place") or {}).get("place_id"), "restaurant:fehd_2297808376")

    def test_same_name_different_units_stay_separate(self):
        from pawplan.tools.place_name_search import search_places_by_name

        wenji = search_places_by_name("文記車仔麵")
        wenji_ids = {p.get("place_id") for p in wenji.get("places") or []}
        self.assertEqual(wenji["match"], "multiple")
        self.assertIn("restaurant:fehd_2263245343", wenji_ids)
        self.assertIn("restaurant:fehd_3163801835", wenji_ids)

        fineprint = search_places_by_name("Fineprint", limit=12)
        fine_ids = {p.get("place_id") for p in fineprint.get("places") or []}
        self.assertIn("restaurant:fehd_3118811906", fine_ids)
        self.assertIn("restaurant:fehd_3118807365", fine_ids)

        branches = self.client.post("/api/chat", json={"message": "深仔記"}).json()
        self.assertEqual(len(branches.get("places") or []), 3)

    def test_differently_named_clinics_are_not_merged(self):
        nearby = search_nearby("restaurant:fehd_2297808376", "vets", radius_km=8, limit=20)
        ids = {row["place_id"] for row in nearby.get("places") or []}
        merged = set()
        for row in nearby.get("places") or []:
            merged.update(row.get("merged_place_ids") or [])
        self.assertIn("gopaw_vet_510", ids | merged)
        self.assertIn("gopaw_vet_511", ids | merged)
        both_kept = "gopaw_vet_510" in ids and "gopaw_vet_511" in ids
        self.assertTrue(both_kept)

    def test_mong_kok_park_query_uses_yau_tsim_mong_records(self):
        res = self.client.post("/api/chat", json={"message": "旺角附近有狗狗公园吗"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(any(t["tool"] == "search_parks" for t in data["tool_trace"]))
        self.assertNotIn("暂无", data["reply"])
        self.assertGreater(len(data.get("places") or []), 0)
        park_ids = [p.get("place_id") for p in data.get("places") or [] if str(p.get("place_id") or "").startswith("park:")]
        self.assertGreater(len(park_ids), 0)
        mapped = self.client.get("/api/explore/map", params={"category": "parks", "district": "Mong Kok", "limit": 50}).json()
        self.assertGreater(mapped.get("count") or 0, 0)

    def test_mong_kok_vet_query_includes_yau_tsim_mong_clinics(self):
        res = self.client.post("/api/chat", json={"message": "旺角有没有兽医诊所"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(any(t["tool"] == "search_places" for t in data["tool_trace"]))
        self.assertNotIn("暂无", data["reply"])
        self.assertGreater(len(data.get("places") or []), 0)

    def test_tai_wai_park_query_uses_sha_tin_locality_records(self):
        res = self.client.post("/api/chat", json={"message": "大围附近有狗公园吗"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(any(t["tool"] == "search_parks" for t in data["tool_trace"]))
        self.assertNotIn("暂无", data["reply"])
        places = data.get("places") or []
        self.assertGreater(len(places), 0)
        for place in places:
            blob = f"{place.get('address') or ''} {place.get('name_zh') or ''} {place.get('name_en') or ''}"
            self.assertTrue("大围" in blob or "大圍" in blob or "Tai Wai" in blob or "tai wai" in blob.lower())
        traditional = self.client.post("/api/chat", json={"message": "大圍附近有狗公園嗎"}).json()
        self.assertNotIn("暂无", traditional["reply"])
        self.assertGreater(len(traditional.get("places") or []), 0)

    def test_tai_wai_restaurant_query_stays_inside_tai_wai(self):
        res = self.client.post("/api/chat", json={"message": "大围有没有获准让狗进入的食肆"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(any(t["tool"] == "search_restaurants" for t in data["tool_trace"]))
        self.assertGreater(data["tool_trace"][0]["result_count"], 0)
        for place in data.get("places") or []:
            blob = f"{place.get('address') or ''} {place.get('name_zh') or ''}"
            self.assertTrue("大围" in blob or "大圍" in blob or "Tai Wai" in blob)

    def test_tseung_kwan_o_park_query_is_not_treated_as_unknown_district(self):
        res = self.client.post("/api/chat", json={"message": "将军澳附近有狗公园吗"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertNotIn("暂无「将军澳」", data["reply"])
        self.assertGreater(len(data.get("places") or []), 0)

    def test_mong_kok_restaurant_query_still_uses_fehd_district(self):
        res = self.client.post("/api/chat", json={"message": "旺角有没有获准让狗进入的食肆"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(any(t["tool"] == "search_restaurants" for t in data["tool_trace"]))
        self.assertEqual(data["tool_trace"][0]["arguments"]["district"], "Mong Kok")
        self.assertGreater(data["tool_trace"][0]["result_count"], 0)

    def test_selected_place_open_does_not_swallow_district_hours_search(self):
        res = self.client.post(
            "/api/chat",
            json={
                "message": "Which Sha Tin parks are open at 10 pm?",
                "place_id": self.restaurant_place_id,
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(any(t["tool"] == "search_parks" for t in data["tool_trace"]))
        self.assertNotEqual((data.get("selected_place") or {}).get("place_id"), self.restaurant_place_id)

    def test_sha_tin_restaurant_reply_uses_district_total_and_filter_map(self):
        conn = get_connection()
        try:
            total = conn.execute(
                "SELECT COUNT(*) FROM restaurants WHERE district = 'Sha Tin' AND dog_permission = 1"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertGreater(total, 5)
        res = self.client.post("/api/chat", json={"message": "沙田有没有获准让狗进入的食肆？"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn(str(total), data["reply"])
        self.assertIn("先列出", data["reply"])
        self.assertEqual(len(data["places"]), 5)
        self.assertEqual(data.get("map_href"), "/explore?category=restaurants&district=Sha+Tin")
        mapped = self.client.get(
            "/api/explore/map",
            params={"category": "restaurants", "district": "Sha Tin", "limit": 2500},
        )
        self.assertEqual(mapped.status_code, 200)
        self.assertEqual(mapped.json()["count"], total)

    def test_sha_tin_inclusive_park_reply_uses_total(self):
        result = self.client.post("/api/parks", json={"district": "Sha Tin", "park_type": "inclusive_park", "limit": 5})
        self.assertEqual(result.status_code, 200)
        payload = result.json()
        total = int(payload.get("total") or 0)
        if total <= 5:
            self.skipTest("Sha Tin inclusive parks are not above the chat cap")
        chat = self.client.post("/api/chat", json={"message": "沙田有没有共享公园？"}).json()
        self.assertIn(str(total), chat["reply"])
        self.assertEqual(len(chat.get("places") or []), 5)
        self.assertIn("park_type=inclusive_park", chat.get("map_href") or "")
        mapped = self.client.get(
            "/api/explore/map",
            params={
                "category": "parks",
                "district": "Sha Tin",
                "park_type": "inclusive_park",
                "limit": 2500,
            },
        ).json()
        self.assertEqual(mapped["count"], total)
        self.assertTrue(all(point.get("place_type") == "inclusive_park" for point in mapped["points"]))

    def test_nearby_map_keeps_listed_place_ids(self):
        chat = self.client.post(
            "/api/chat",
            json={
                "message": "这家餐厅附近有什么狗公园？",
                "place_id": self.restaurant_place_id,
            },
        ).json()
        self.assertEqual(chat.get("map_mode"), "nearby")
        href = chat.get("map_href") or ""
        self.assertTrue(href.startswith("/explore?ids="))
        self.assertNotIn("category=parks", href)


if __name__ == "__main__":
    unittest.main()
