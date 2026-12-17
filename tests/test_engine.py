"""
Unit tests for SearchEngine, SearchPlanner, and DeepLink generator.
"""

from datetime import date
import os
import tempfile
import unittest

from config import SearchConfig
from database.db import Database
from engine.deep_links import generate_deep_links
from engine.search_planner import SearchPlanner
from engine.search_engine import SearchEngine
from providers.mock_provider import MockFlightProvider
from providers.direct_google_flights import DirectGoogleFlightsProvider
from tests.test_filters import create_sample_itinerary


class TestEngineAndPlanner(unittest.TestCase):
    def setUp(self):
        self.temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        self.temp_file.close()
        self.db = Database(self.temp_file.name)

    def tearDown(self):
        if os.path.exists(self.temp_file.name):
            os.remove(self.temp_file.name)

    def test_direct_google_flights_provider_parsing(self):
        provider = DirectGoogleFlightsProvider()
        mock_html = """
        <html>
        <div aria-label="Ab 353 Euro. Flug mit Scoot mit einer Zwischenlandung. Abflug von Flughafen Wien Schwechat am Donnerstag, August 5, 10:25 und Ankunft an Flughafen Kuala Lumpur am Freitag, August 6, 06:20. Gesamtdauer: 13 Std. 55 Min.. Zwischenstopp (1 von 1) ist ein Zwischenstopp mit einer Dauer von 1 Std. im Singapore Changi Airport in Singapur. Flug auswählen"></div>
        </html>
        """
        legs = provider._parse_aria_labels(mock_html, "VIE", "KUL", "2027-08-05")
        self.assertGreater(len(legs), 0)
        self.assertEqual(legs[0].origin, "VIE")
        self.assertEqual(legs[0].destination, "KUL")
        self.assertEqual(legs[0].price, 353.0)
        self.assertIn("Scoot", legs[0].airlines)

    def test_search_planner_generates_valid_items(self):
        cfg = SearchConfig(departure_step_days=10)  # Quick stride
        planner = SearchPlanner(cfg)
        plan = planner.generate_plan()

        self.assertGreater(len(plan), 0)
        for item in plan:
            # Check outbound in August
            out_dt = date.fromisoformat(item.outbound_date)
            self.assertEqual(out_dt.year, 2027)
            self.assertEqual(out_dt.month, 8)

            # Check durations
            self.assertIn(item.vietnam_days, [12, 13, 14])
            self.assertIn(item.stopover_days, [3, 4])

            # Check open jaw
            self.assertIn((item.vietnam_entry, item.vietnam_exit), [("HAN", "SGN"), ("SGN", "HAN")])

    def test_deep_links_generation(self):
        itin = create_sample_itinerary()
        links = generate_deep_links(itin)

        self.assertIn("google_flights", links)
        self.assertIn("kayak", links)
        self.assertIn("skyscanner", links)

        self.assertTrue(links["google_flights"].startswith("https://www.google.com/travel/flights?q="))
        self.assertIn("kayak.de/flights", links["kayak"])
        self.assertIn("skyscanner.de/transport/flights", links["skyscanner"])

    def test_search_engine_execution_with_mock_provider(self):
        cfg = SearchConfig(
            flight_provider="mock",
            departure_step_days=10,
            sqlite_db_path=self.temp_file.name,
            max_price_eur=800.0,
        )
        provider = MockFlightProvider()
        engine = SearchEngine(cfg=cfg, db=self.db, provider=provider)

        valid_deals, deals_to_notify = engine.execute_search(max_deals=15)

        self.assertGreater(len(valid_deals), 0)
        self.assertGreater(len(deals_to_notify), 0)

        for deal in valid_deals:
            self.assertLessEqual(deal.total_price, 800.0)
            self.assertIn(deal.stopover_hub, cfg.allowed_stopover_hubs)
            self.assertNotIn(deal.stopover_hub, ["BKK", "DMK"])
            self.assertIn((deal.vietnam_entry, deal.vietnam_exit), [("HAN", "SGN"), ("SGN", "HAN")])
            self.assertLessEqual(date.fromisoformat(deal.return_arrival_date), cfg.latest_return_arrival_date)


if __name__ == "__main__":
    unittest.main()
