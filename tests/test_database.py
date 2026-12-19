"""
Unit tests for Database layer (deals, caching, price drops).
"""

import os
import tempfile
import unittest
from database.db import Database
from tests.test_filters import create_sample_itinerary


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        self.temp_file.close()
        self.db = Database(self.temp_file.name)

    def tearDown(self):
        if os.path.exists(self.temp_file.name):
            os.remove(self.temp_file.name)

    def test_save_new_deal(self):
        itin = create_sample_itinerary(total_price=740.0)
        is_new, is_price_drop, prev_price = self.db.save_deal(itin)

        self.assertTrue(is_new)
        self.assertFalse(is_price_drop)
        self.assertIsNone(prev_price)

        deals = self.db.get_best_deals(max_price=800.0)
        self.assertEqual(len(deals), 1)
        self.assertEqual(deals[0]["total_price"], 740.0)

    def test_deduplicate_identical_deal(self):
        itin = create_sample_itinerary(total_price=740.0)
        self.db.save_deal(itin)

        # Same deal saved again without price change
        is_new, is_price_drop, prev_price = self.db.save_deal(itin)
        self.assertFalse(is_new)
        self.assertFalse(is_price_drop)
        self.assertEqual(prev_price, 740.0)

        deals = self.db.get_best_deals()
        self.assertEqual(len(deals), 1)

    def test_price_drop_detection(self):
        itin = create_sample_itinerary(total_price=780.0)
        self.db.save_deal(itin)
        self.db.mark_notified([itin.signature])

        # Price drops from 780 to 750 (difference 30 EUR >= 10 EUR)
        itin_cheaper = create_sample_itinerary(total_price=750.0)
        is_new, is_price_drop, prev_price = self.db.save_deal(itin_cheaper)

        self.assertFalse(is_new)
        self.assertTrue(is_price_drop)
        self.assertEqual(prev_price, 780.0)

    def test_minor_price_drop_below_threshold(self):
        itin = create_sample_itinerary(total_price=780.0)
        self.db.save_deal(itin)
        self.db.mark_notified([itin.signature])

        # Price drops from 780 to 775 (difference 5 EUR < 10 EUR threshold)
        itin_minor = create_sample_itinerary(total_price=775.0)
        is_new, is_price_drop, prev_price = self.db.save_deal(itin_minor)

        self.assertFalse(is_new)
        self.assertFalse(is_price_drop)

    def test_cache_put_get(self):
        cache_key = "test_key_123"
        payload = [{"origin": "MUC", "dest": "KUL", "price": 250.0}]
        self.db.set_cached_search(cache_key, payload, ttl_hours=2)

        retrieved = self.db.get_cached_search(cache_key)
        self.assertEqual(retrieved, payload)

        # Non-existent key
        self.assertIsNone(self.db.get_cached_search("missing_key"))

    def test_dach_origin_airports_and_geo_nearby_hubs_in_sqlite(self):
        origins = set(self.db.get_origin_airports())
        # Must include major DE airports + BSL, SZG, VIE, ZRH
        for required in ["FRA", "MUC", "BER", "DUS", "HAM", "STR", "CGN", "HAJ", "NUE", "BSL", "SZG", "VIE", "ZRH"]:
            self.assertIn(required, origins)
        self.assertGreaterEqual(len(origins), 25)

        # Nearby stopover hubs for Japan (NRT, KIX) within 2500 km
        nearby_jp = self.db.find_nearby_stopover_hubs(["NRT", "KIX"], max_distance_km=2500.0)
        self.assertIn("ICN", nearby_jp)
        self.assertIn("TPE", nearby_jp)
        self.assertIn("PVG", nearby_jp)
        self.assertNotIn("NRT", nearby_jp)
        self.assertNotIn("KIX", nearby_jp)

        # Forbidden stopover exclusion works for Vietnam too
        nearby_vn = self.db.find_nearby_stopover_hubs(
            ["HAN", "SGN"], max_distance_km=3000.0, forbidden=["BKK", "DMK"]
        )
        self.assertIn("HKG", nearby_vn)
        self.assertIn("SIN", nearby_vn)
        self.assertNotIn("BKK", nearby_vn)
        self.assertNotIn("DMK", nearby_vn)

    def test_analytics_batch_tables_and_summary(self):
        combos_written = self.db.upsert_route_combinations_batch([
            (
                "hash1", "STOPOVER_OUTBOUND", "ZRH", "BSL", "ICN", "NRT", "KIX",
                "2027-08-01", "2027-08-05", "2027-08-17", 12, 3, "VALID_DEAL", 520.0, 680.0,
                "2027-01-01T10:00:00",
            ),
            (
                "hash2", "STOPOVER_INBOUND", "BER", "BER", "TPE", "NRT", "KIX",
                "2027-08-01", "2027-08-14", "2027-08-17", 12, 3, "PRUNED_OUTER", 950.0, None,
                "2027-01-01T10:00:00",
            ),
        ])
        self.assertEqual(combos_written, 2)

        obs_written = self.db.record_leg_observations_batch([
            ("ZRH", "ICN", "2027-08-01", 280.0, 3, "KE", 0, 660, "mock", "2027-01-01T10:00:00"),
            ("KIX", "BSL", "2027-08-17", 240.0, 2, "LX", 1, 780, "mock", "2027-01-01T10:00:00"),
        ])
        self.assertEqual(obs_written, 2)

        summary = self.db.get_analytics_summary()
        self.assertGreaterEqual(summary["origin_candidates"], 25)
        self.assertEqual(summary["route_combinations_by_status"]["VALID_DEAL"], 1)
        self.assertEqual(summary["route_combinations_by_status"]["PRUNED_OUTER"], 1)
        self.assertEqual(summary["leg_price_observations"], 2)

    def test_streaming_analytics_export_and_views(self):
        self.db.upsert_route_combinations_batch([
            (
                "h_rt", "HUB_ROUNDTRIP", "MUC", "MUC", "KUL", "HAN", "SGN",
                "2027-08-01", "2027-08-05", "2027-08-17", 12, 3, "VALID_DEAL", 410.0, 560.0,
                "2027-01-01T10:00:00", 4, "KUL", 0, "2027-08-18", "ROUNDTRIP_HUB_COMBO",
                650.0, 410.0, None, 1,
            ),
        ])
        self.db.record_roundtrip_observations_batch([
            ("MUC", "KUL", "2027-08-01", "2027-08-18", 410.0, "mock", "2027-01-01T10:00:00"),
        ])
        self.db.record_combination_observations_batch([
            (
                1, "h_rt", "HUB_ROUNDTRIP", 4, "MUC", "MUC", "KUL", "KUL", "HAN", "SGN",
                "2027-08-01", "2027-08-19", 12, 3, 0, "VALID_DEAL", "ROUNDTRIP_HUB_COMBO",
                650.0, 410.0, None, 560.0, "mock", "2027-01-01T10:00:00",
            ),
        ])

        # Verify analytical SQL views
        cursor = self.db._conn.cursor()
        cursor.execute("SELECT * FROM v_pattern_price_comparison WHERE pattern = 'HUB_ROUNDTRIP'")
        row = cursor.fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["avg_savings_vs_one_way"], 90.0)

        cursor.execute("SELECT * FROM v_stopover_hub_analytics WHERE stopover_hub = 'KUL'")
        hub_row = cursor.fetchone()
        self.assertIsNotNone(hub_row)
        self.assertEqual(hub_row["hub_country"], "MY")

        # Verify streaming exports (JSONL & CSV)
        with tempfile.TemporaryDirectory() as tmpdir:
            counts_jsonl = self.db.export_analytics(tmpdir, fmt="jsonl", chunk_size=10)
            self.assertEqual(counts_jsonl["route_combinations"], 1)
            self.assertEqual(counts_jsonl["roundtrip_price_observations"], 1)
            self.assertEqual(counts_jsonl["combination_price_observations"], 1)
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "combination_price_observations.jsonl")))

            counts_csv = self.db.export_analytics(tmpdir, fmt="csv", chunk_size=10)
            self.assertEqual(counts_csv["route_combinations"], 1)
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "route_combinations.csv")))


if __name__ == "__main__":
    unittest.main()
