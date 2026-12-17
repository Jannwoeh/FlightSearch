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


if __name__ == "__main__":
    unittest.main()
