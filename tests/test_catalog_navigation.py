import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pawplan.api.main import app
from pawplan.database.db import get_connection
from pawplan.tools.search_parks import search_parks
from pawplan.tools.search_restaurants import search_restaurants


@patch.dict(os.environ, {"PAWPLAN_FORCE_DEV": "1"})
class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.history = []

    def ask(self, question):
        response = self.client.post("/api/chat", json={"message": question, "history": self.history})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        event = data["tool_trace"][-1]
        self.history.extend([
            {"role": "user", "content": question},
            {"role": "assistant", "content": data["reply"], "position": event.get("position")},
        ])
        return data["reply"], event

    def test_all_districts_covered(self):
        db = get_connection()
        self.addCleanup(db.close)
        for table, where, search in [
            ("parks", "1", search_parks),
            ("restaurants", "dog_permission=1", search_restaurants),
        ]:
            for district, n in db.execute(f"SELECT district, count(*) FROM {table} WHERE {where} GROUP BY district"):
                result = search(district)
                self.assertEqual((result["total_count"], len(result[table])), (n, n), district)
                self.assertFalse(result["has_more"])

    def test_duplicate_names_and_last_record(self):
        rows = search_restaurants("Wan Chai")["restaurants"]
        _, first = self.ask("湾仔有哪些获准带狗的餐厅？")
        self.assertEqual(first["total_count"], len(rows))
        for n, question in [(6, "第六个"), (7, "第7家餐厅呢？"), (len(rows), f"第{len(rows)}家")]:
            reply, event = self.ask(question)
            self.assertIn(rows[n-1]["licence_no"], reply)
            self.assertEqual(event["result_count"], 1)
        reply, event = self.ask("下一页")
        self.assertEqual(event["result_count"], 0)
        self.assertIn(str(len(rows)), reply)

    def test_named_branch_and_direct_ordinal(self):
        reply, _ = self.ask("湾仔的 ASK FOR ALONZO 餐厅可以带狗吗？")
        self.assertIn("ASK FOR ALONZO", reply)
        reply, _ = self.ask("湾仔第六家餐厅")
        self.assertIn("6. **ASK FOR ALONZO", reply)

    def test_park_totals_and_filter(self):
        result = self.client.post("/api/parks", json={"district": "Central/Western", "limit": 5}).json()
        self.assertEqual(result["count"], 5)
        self.assertTrue(result["has_more"])
        self.assertEqual(sum(result["type_counts"].values()), result["total_count"])
        self.assertGreater(result["type_counts"]["inclusive_park"], 0)
        self.ask("中西区有哪些宠物共享公园？")
        for end in (10, 15):
            reply, event = self.ask("下一页")
            self.assertEqual(event["position"]["end"], end)
            self.assertEqual(event["arguments"]["park_type"], "inclusive_park")
            self.assertIn(f"{end}. **", reply)

    def test_text_history_and_cuisine(self):
        self.history = [{"role": "user", "content": "湾仔有哪些餐厅？"},
                        {"role": "assistant", "content": "以下列出前五家。"}]
        reply, _ = self.ask("第六個")
        self.assertIn("ASK FOR ALONZO", reply)
        self.ask("沙田的日本料理餐厅有哪些？")
        reply, event = self.ask("第六家")
        self.assertEqual(event["arguments"]["cuisine"], "japanese")
        self.assertEqual(event["result_count"], 0)
        self.assertIn("没有第 6 条", reply)

    def test_large_api_limits(self):
        for route, district in [("parks", "Central/Western"), ("search", "Wan Chai")]:
            response = self.client.post("/api/" + route, json={"district": district, "limit": 10000})
            self.assertEqual(response.status_code, 200)
            self.assertGreater(response.json()["count"], 5)
            self.assertFalse(response.json()["has_more"])
