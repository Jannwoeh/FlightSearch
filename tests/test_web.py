"""
Unit tests for the zero-dependency Web Dashboard & Big-Data Analytics REST API.
"""

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from config import SearchConfig
from database.db import Database
from tests.test_filters import create_sample_itinerary
from web.server import create_server


class TestWebDashboard(unittest.TestCase):
    def setUp(self):
        self.temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        self.temp_file.close()
        self.db = Database(self.temp_file.name)

        # Seed sample deals & analytics combinations
        itin_rt = create_sample_itinerary(origin="MUC", return_airport="MUC", stopover_hub="KUL", total_price=590.0)
        itin_rt.pattern = "HUB_ROUNDTRIP"
        itin_rt.pricing_mode = "ROUNDTRIP_HUB_COMBO"
        itin_rt.one_way_total_price = 690.0
        self.db.save_deal(itin_rt)

        itin_ow = create_sample_itinerary(origin="FRA", return_airport="STR", stopover_hub="SIN", total_price=740.0)
        itin_ow.pattern = "STOPOVER_OUTBOUND"
        itin_ow.pricing_mode = "ONE_WAY_SUM"
        self.db.save_deal(itin_ow)

        self.db.upsert_route_combinations_batch([
            (
                "web_h1", "HUB_ROUNDTRIP", "MUC", "MUC", "KUL", "HAN", "SGN",
                "2027-08-05", "2027-08-09", "2027-08-21", 12, 3, "VALID_DEAL", 410.0, 590.0,
                "2027-01-01T10:00:00", 4, "KUL", 0, "2027-08-22", "ROUNDTRIP_HUB_COMBO",
                690.0, 410.0, None, 1,
            ),
            (
                "web_h2", "STOPOVER_OUTBOUND", "FRA", "STR", "SIN", "HAN", "SGN",
                "2027-08-08", "2027-08-12", "2027-08-24", 12, 3, "VALID_DEAL", 520.0, 740.0,
                "2027-01-01T10:00:00", 3, "", 0, "", "ONE_WAY_SUM",
                740.0, None, None, 1,
            ),
        ])

        cfg = SearchConfig(flight_provider="mock", sqlite_db_path=self.temp_file.name)
        self.server = create_server(host="127.0.0.1", port=0, cfg=cfg, db=self.db)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        if os.path.exists(self.temp_file.name):
            os.remove(self.temp_file.name)

    def _get_json(self, path: str):
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def test_static_frontend_assets_served(self):
        for path, marker in [
            ("/", "FlightSearch"),
            ("/static/styles.css", "--bg:"),
            ("/static/app.js", "loadSummary"),
        ]:
            with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                body = resp.read().decode("utf-8")
                self.assertIn(marker, body)

    def test_summary_and_filtered_deals_api(self):
        summary = self._get_json("/api/summary")
        self.assertEqual(summary["kpis"]["cheapest_price"], 590.0)
        self.assertEqual(summary["kpis"]["total_combinations_evaluated"], 2)

        all_deals = self._get_json("/api/deals")
        self.assertEqual(all_deals["count"], 2)
        self.assertEqual(all_deals["deals"][0]["total_price"], 590.0)

        rt_only = self._get_json("/api/deals?pricing_mode=ROUNDTRIP_HUB_COMBO&max_price=650")
        self.assertEqual(rt_only["count"], 1)
        self.assertEqual(rt_only["deals"][0]["pattern"], "HUB_ROUNDTRIP")

    def test_analytics_views_and_price_trend_endpoints(self):
        patterns = self._get_json("/api/analytics/patterns")["patterns"]
        self.assertGreaterEqual(len(patterns), 2)

        hubs = self._get_json("/api/analytics/hubs")["hubs"]
        hub_codes = {h["stopover_hub"] for h in hubs}
        self.assertIn("KUL", hub_codes)
        self.assertIn("SIN", hub_codes)

        trend = self._get_json("/api/analytics/price-trend")["series"]
        self.assertEqual([t["outbound_date"] for t in trend], ["2027-08-05", "2027-08-08"])

    def test_streaming_export_and_validation(self):
        with urllib.request.urlopen(f"{self.base_url}/api/export?table=route_combinations&format=jsonl", timeout=5) as resp:
            lines = [line for line in resp.read().decode("utf-8").strip().splitlines() if line]
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[0])["pattern"], "HUB_ROUNDTRIP")

        with urllib.request.urlopen(f"{self.base_url}/api/export?table=route_combinations&format=csv", timeout=5) as resp:
            csv_text = resp.read().decode("utf-8")
            self.assertIn("combo_hash", csv_text)
            self.assertIn("HUB_ROUNDTRIP", csv_text)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"{self.base_url}/api/export?table=sqlite_master&format=jsonl", timeout=5)
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
