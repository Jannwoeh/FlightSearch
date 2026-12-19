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
            if item.pattern == "NO_STOPOVER":
                self.assertEqual(item.stopover_days, 0)
            else:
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
            if deal.pattern != "NO_STOPOVER":
                self.assertIn(deal.stopover_hub, cfg.allowed_stopover_hubs)
            self.assertNotIn(deal.stopover_hub, ["BKK", "DMK"])
            self.assertIn((deal.vietnam_entry, deal.vietnam_exit), [("HAN", "SGN"), ("SGN", "HAN")])
            self.assertLessEqual(date.fromisoformat(deal.return_arrival_date), cfg.latest_return_arrival_date)

    def test_planner_and_engine_airport_agnostic_single_and_multi_destinations(self):
        # 1 destination airport -> round-trip works without HAN/SGN
        cfg_single = SearchConfig(
            flight_provider="mock",
            origin_airports=["BER"],
            return_airports=["ZRH", "BSL", "GVA"],
            destination_airports=["NRT"],
            allowed_stopover_hubs=["ICN"],
            departure_step_days=15,
            min_vietnam_days=12,
            max_vietnam_days=12,
            min_stopover_days=3,
            max_stopover_days=3,
            sqlite_db_path=self.temp_file.name,
            max_price_eur=900.0,
        )
        plan_single = SearchPlanner(cfg_single).generate_plan()
        self.assertGreater(len(plan_single), 0)
        self.assertEqual({p.return_airport for p in plan_single}, {"ZRH", "BSL", "GVA"})
        self.assertEqual({(p.vietnam_entry, p.vietnam_exit) for p in plan_single}, {("NRT", "NRT")})

        engine = SearchEngine(cfg=cfg_single, db=self.db, provider=MockFlightProvider())
        deals, _ = engine.execute_search(max_deals=10)
        self.assertGreater(len(deals), 0)
        for deal in deals:
            self.assertEqual(deal.origin, "BER")
            self.assertIn(deal.return_airport, ["ZRH", "BSL", "GVA"])
            self.assertEqual((deal.vietnam_entry, deal.vietnam_exit), ("NRT", "NRT"))
            if deal.pattern != "NO_STOPOVER":
                self.assertEqual(deal.stopover_hub, "ICN")

        # 3 destination airports with open-jaw -> all 6 directed (a != b) pairs
        cfg_three = SearchConfig(
            origin_airports=["HAM"],
            destination_airports=["NRT", "KIX", "FUK"],
            allowed_stopover_hubs=["TPE"],
            require_destination_open_jaw=True,
            departure_step_days=15,
            min_vietnam_days=12,
            max_vietnam_days=12,
            min_stopover_days=3,
            max_stopover_days=3,
        )
        plan_three = SearchPlanner(cfg_three).generate_plan()
        pairs = {(p.vietnam_entry, p.vietnam_exit) for p in plan_three}
        self.assertEqual(len(pairs), 6)
        self.assertTrue(all(a != b for a, b in pairs))

    def test_two_stage_pruning_skips_leg2_when_outer_legs_exceed_budget(self):
        from database.models import FlightLeg, FlightSegment
        from providers.base import FlightProvider

        class CountingExpensiveProvider(FlightProvider):
            def __init__(self):
                self.queried = []

            def search_multi_city(self, legs):
                return []

            def search_leg(self, origin: str, destination: str, travel_date: str):
                self.queried.append((origin, destination, travel_date))
                seg = FlightSegment(
                    airline_code="LH",
                    airline_name="Lufthansa",
                    flight_number="LH100",
                    departure_airport=origin,
                    arrival_airport=destination,
                    departure_time=f"{travel_date}T10:00:00",
                    arrival_time=f"{travel_date}T18:00:00",
                    duration_minutes=480,
                    layover_airports=[],
                )
                return [
                    FlightLeg(
                        origin=origin,
                        destination=destination,
                        departure_date=travel_date,
                        arrival_date=travel_date,
                        departure_time=f"{travel_date}T10:00:00",
                        arrival_time=f"{travel_date}T18:00:00",
                        price=500.0,  # Leg 1 + Leg 3 = 1000 EUR > 800 EUR budget
                        segments=[seg],
                    )
                ]

        cfg = SearchConfig(
            origin_airports=["MUC"],
            destination_airports=["NRT"],
            allowed_stopover_hubs=["TPE"],
            departure_step_days=30,
            min_vietnam_days=12,
            max_vietnam_days=12,
            min_stopover_days=3,
            max_stopover_days=3,
            max_price_eur=800.0,
            sqlite_db_path=self.temp_file.name,
        )
        provider = CountingExpensiveProvider()
        engine = SearchEngine(cfg=cfg, db=self.db, provider=provider, no_cache=True)
        deals, _ = engine.execute_search()

        self.assertEqual(deals, [])
        self.assertGreater(len(provider.queried), 0)
        # Leg 2 routes (TPE->NRT or NRT->TPE) must NEVER have been queried!
        leg2_queries = [q for q in provider.queried if {q[0], q[1]} == {"TPE", "NRT"}]
        self.assertEqual(leg2_queries, [])

    def test_auto_nearby_stopover_hubs_and_analytics_persistence(self):
        cfg = SearchConfig(
            flight_provider="mock",
            origin_airports=["BER", "BSL", "ZRH"],
            destination_airports=["NRT", "KIX"],
            allowed_stopover_hubs=[],
            auto_nearby_stopover_hubs=True,
            stopover_max_distance_km=2500.0,
            max_stopover_hubs=3,
            departure_step_days=20,
            min_vietnam_days=12,
            max_vietnam_days=12,
            min_stopover_days=3,
            max_stopover_days=3,
            max_price_eur=900.0,
            sqlite_db_path=self.temp_file.name,
        )
        # Auto-discovered stopovers should be geographically near Japan (e.g. ICN, PVG, TPE)
        hubs = cfg.effective_stopover_hubs
        self.assertGreater(len(hubs), 0)
        self.assertLessEqual(len(hubs), 3)
        self.assertNotIn("NRT", hubs)
        self.assertNotIn("KIX", hubs)

        engine = SearchEngine(cfg=cfg, db=self.db, provider=MockFlightProvider(), no_cache=True)
        deals, _ = engine.execute_search(max_deals=10)
        self.assertGreater(len(deals), 0)

        # Verify analytical tables were populated in batch
        summary = self.db.get_analytics_summary()
        self.assertGreater(summary["leg_price_observations"], 0)
        self.assertGreater(sum(summary["route_combinations_by_status"].values()), 0)
        self.assertGreater(summary["combination_observations"], 0)

    def test_direct_provider_parses_german_thousands_separator_price(self):
        provider = DirectGoogleFlightsProvider()
        mock_html = """
        <html>
        <div aria-label="Ab 1.250 Euro. Nonstop-Flug mit Vietnam Airlines. Abflug von Flughafen Frankfurt am Sonntag, August 1, 14:15 und Ankunft an Flughafen Hanoi am Montag, August 2, 06:30. Gesamtdauer: 11 Std. 15 Min.. Flug auswählen"></div>
        <div aria-label="Ab 353 Euro. Flug mit Scoot mit einer Zwischenlandung. Abflug von Flughafen Wien Schwechat am Donnerstag, August 5, 10:25 und Ankunft an Flughafen Kuala Lumpur am Freitag, August 6, 06:20. Gesamtdauer: 13 Std. 55 Min.. Flug auswählen"></div>
        </html>
        """
        legs = provider._parse_aria_labels(mock_html, "FRA", "HAN", "2027-08-01")
        prices = sorted(leg.price for leg in legs)
        self.assertEqual(prices, [353.0, 1250.0])

    def test_exhaustive_patterns_and_roundtrip_multi_city_pricing(self):
        cfg = SearchConfig(
            flight_provider="mock",
            origin_airports=["MUC"],
            return_airports=["MUC"],
            destination_airports=["HAN", "SGN"],
            allowed_stopover_hubs=["KUL", "SIN"],
            include_no_stopover=True,
            include_hub_roundtrip=True,
            include_double_stopover=True,
            enable_roundtrip_pricing=True,
            enable_multi_city_pricing=True,
            departure_step_days=25,
            min_vietnam_days=12,
            max_vietnam_days=12,
            min_stopover_days=3,
            max_stopover_days=3,
            max_price_eur=950.0,
            sqlite_db_path=self.temp_file.name,
        )
        plan = SearchPlanner(cfg).generate_plan()
        patterns = {p.pattern for p in plan}
        self.assertIn("NO_STOPOVER", patterns)
        self.assertIn("STOPOVER_OUTBOUND", patterns)
        self.assertIn("STOPOVER_INBOUND", patterns)
        self.assertIn("HUB_ROUNDTRIP", patterns)
        self.assertIn("DOUBLE_STOPOVER", patterns)

        engine = SearchEngine(cfg=cfg, db=self.db, provider=MockFlightProvider(), no_cache=True)
        deals, _ = engine.execute_search(max_deals=30)
        self.assertGreater(len(deals), 0)

        summary = self.db.get_analytics_summary()
        self.assertGreater(summary["roundtrip_price_observations"], 0)
        self.assertGreater(summary["combination_observations"], 0)
        self.assertIn("HUB_ROUNDTRIP", summary["route_combinations_by_pattern"])
        # At least one deal should benefit from ROUNDTRIP or MULTI_CITY pricing
        pricing_modes = {d.pricing_mode for d in deals}
        self.assertTrue(
            bool(pricing_modes & {"ROUNDTRIP_HUB_COMBO", "ROUNDTRIP_DIRECT", "MULTI_CITY_TICKET"}),
            f"Expected composite pricing mode in {pricing_modes}",
        )

    def test_top_n_leg_fallback_picks_second_cheapest_when_cheapest_exceeds_deadline(self):
        from database.models import FlightLeg, FlightSegment
        from providers.base import FlightProvider

        class FallbackTestProvider(FlightProvider):
            def search_leg(self, origin: str, destination: str, travel_date: str):
                if origin == "SGN" and destination == "MUC":
                    # Cheapest arrives Aug 30 (> deadline Aug 29); second cheapest arrives same day Aug 29!
                    return [
                        FlightLeg(
                            origin=origin, destination=destination,
                            departure_date=travel_date, arrival_date="2027-08-30",
                            departure_time=f"{travel_date}T23:50:00", arrival_time="2027-08-30T07:30:00",
                            price=200.0,
                            segments=[FlightSegment("VN1", "VN", "Vietnam Airlines", origin, destination,
                                                    f"{travel_date}T23:50:00", "2027-08-30T07:30:00")],
                        ),
                        FlightLeg(
                            origin=origin, destination=destination,
                            departure_date=travel_date, arrival_date="2027-08-29",
                            departure_time=f"{travel_date}T09:00:00", arrival_time="2027-08-29T16:30:00",
                            price=220.0,
                            segments=[FlightSegment("VN2", "VN", "Vietnam Airlines", origin, destination,
                                                    f"{travel_date}T09:00:00", "2027-08-29T16:30:00")],
                        ),
                    ]
                return [
                    FlightLeg(
                        origin=origin, destination=destination,
                        departure_date=travel_date, arrival_date=travel_date,
                        departure_time=f"{travel_date}T10:00:00", arrival_time=f"{travel_date}T18:00:00",
                        price=200.0,
                        segments=[FlightSegment("VN3", "VN", "Vietnam Airlines", origin, destination,
                                                f"{travel_date}T10:00:00", f"{travel_date}T18:00:00")],
                    )
                ]

            def search_multi_city(self, slices):
                return []

        cfg = SearchConfig(
            origin_airports=["MUC"],
            return_airports=["MUC"],
            destination_airports=["HAN", "SGN"],
            allowed_stopover_hubs=[],
            include_no_stopover=True,
            include_hub_roundtrip=False,
            enable_roundtrip_pricing=False,
            outbound_start_date=date(2027, 8, 16),
            outbound_end_date=date(2027, 8, 16),
            latest_return_arrival_date=date(2027, 8, 29),
            min_vietnam_days=12,
            max_vietnam_days=12,
            max_price_eur=800.0,
            max_leg_candidates_per_slice=3,
            sqlite_db_path=self.temp_file.name,
        )
        engine = SearchEngine(cfg=cfg, db=self.db, provider=FallbackTestProvider(), no_cache=True)
        deals, _ = engine.execute_search(max_deals=5)
        sgn_return_deals = [d for d in deals if d.vietnam_exit == "SGN"]
        self.assertEqual(len(sgn_return_deals), 1)
        self.assertEqual(sgn_return_deals[0].return_arrival_date, "2027-08-29")
        self.assertEqual(sgn_return_deals[0].total_price, 420.0)

    def test_multi_city_pricing_rescues_over_budget_one_way_combination(self):
        from database.models import FlightLeg, FlightSegment
        from providers.base import FlightProvider

        class MultiCityRescueProvider(FlightProvider):
            def search_leg(self, origin: str, destination: str, travel_date: str):
                # Each leg is 300 EUR -> 3 one-ways = 900 EUR (> 800 EUR budget)
                return [
                    FlightLeg(
                        origin=origin, destination=destination,
                        departure_date=travel_date, arrival_date=travel_date,
                        departure_time=f"{travel_date}T10:00:00", arrival_time=f"{travel_date}T18:00:00",
                        price=300.0,
                        segments=[FlightSegment("VN9", "VN", "Vietnam Airlines", origin, destination,
                                                f"{travel_date}T10:00:00", f"{travel_date}T18:00:00")],
                    )
                ]

            def search_multi_city(self, slices):
                return []

            def search_multi_city_price(self, slices):
                # Combined through-fare is 680 EUR (<= 800 EUR budget!)
                return 680.0

        cfg = SearchConfig(
            origin_airports=["MUC"],
            return_airports=["STR"],
            destination_airports=["HAN", "SGN"],
            allowed_stopover_hubs=["KUL"],
            include_no_stopover=False,
            include_hub_roundtrip=False,
            enable_roundtrip_pricing=False,
            enable_multi_city_pricing=True,
            outbound_start_date=date(2027, 8, 5),
            outbound_end_date=date(2027, 8, 5),
            min_vietnam_days=12,
            max_vietnam_days=12,
            min_stopover_days=3,
            max_stopover_days=3,
            max_price_eur=800.0,
            sqlite_db_path=self.temp_file.name,
        )
        engine = SearchEngine(cfg=cfg, db=self.db, provider=MultiCityRescueProvider(), no_cache=True)
        deals, _ = engine.execute_search(max_deals=5)
        self.assertGreater(len(deals), 0)
        self.assertEqual(deals[0].total_price, 680.0)
        self.assertEqual(deals[0].pricing_mode, "MULTI_CITY_TICKET")
        self.assertEqual(deals[0].one_way_total_price, 900.0)


if __name__ == "__main__":
    unittest.main()
