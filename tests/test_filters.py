"""
Unit tests for strict filter validation rules.
"""

import unittest
from database.models import Itinerary, FlightLeg, FlightSegment
from engine.filters import (
    validate_middle_east_exclusion,
    validate_stopover_rules,
    validate_vietnam_open_jaw,
    validate_dates_and_airports,
    validate_price_limit,
    validate_all_filters,
    is_middle_east_airport,
    is_middle_east_airline,
)


from engine.deep_links import generate_deep_links


def create_sample_itinerary(
    origin="MUC",
    return_airport="STR",
    stopover_hub="KUL",
    vietnam_entry="HAN",
    vietnam_exit="SGN",
    outbound_date="2027-08-05",
    return_arrival_date="2027-08-24",
    vietnam_days=13,
    stopover_days=4,
    total_price=720.0,
    airline_code="VN",
    airline_name="Vietnam Airlines",
    layovers=None,
) -> Itinerary:
    if layovers is None:
        layovers = []

    seg1 = FlightSegment(
        flight_number="VN101",
        airline_code=airline_code,
        airline_name=airline_name,
        departure_airport=origin,
        arrival_airport=stopover_hub,
        departure_time=f"{outbound_date}T10:00:00",
        arrival_time=f"2027-08-06T06:00:00",
        layover_airports=layovers,
    )
    leg1 = FlightLeg(
        origin=origin,
        destination=stopover_hub,
        departure_date=outbound_date,
        arrival_date="2027-08-06",
        departure_time=f"{outbound_date}T10:00:00",
        arrival_time="2027-08-06T06:00:00",
        price=280.0,
        segments=[seg1],
    )

    seg2 = FlightSegment(
        flight_number="AK512",
        airline_code="AK",
        airline_name="AirAsia",
        departure_airport=stopover_hub,
        arrival_airport=vietnam_entry,
        departure_time="2027-08-10T11:00:00",
        arrival_time="2027-08-10T14:30:00",
    )
    leg2 = FlightLeg(
        origin=stopover_hub,
        destination=vietnam_entry,
        departure_date="2027-08-10",
        arrival_date="2027-08-10",
        departure_time="2027-08-10T11:00:00",
        arrival_time="2027-08-10T14:30:00",
        price=60.0,
        segments=[seg2],
    )

    seg3 = FlightSegment(
        flight_number="VN102",
        airline_code=airline_code,
        airline_name=airline_name,
        departure_airport=vietnam_exit,
        arrival_airport=return_airport,
        departure_time="2027-08-23T23:00:00",
        arrival_time=f"{return_arrival_date}T07:00:00",
    )
    leg3 = FlightLeg(
        origin=vietnam_exit,
        destination=return_airport,
        departure_date="2027-08-23",
        arrival_date=return_arrival_date,
        departure_time="2027-08-23T23:00:00",
        arrival_time=f"{return_arrival_date}T07:00:00",
        price=380.0,
        segments=[seg3],
    )

    itin = Itinerary(
        pattern="STOPOVER_OUTBOUND",
        origin=origin,
        return_airport=return_airport,
        stopover_hub=stopover_hub,
        vietnam_entry=vietnam_entry,
        vietnam_exit=vietnam_exit,
        outbound_date=outbound_date,
        return_arrival_date=return_arrival_date,
        vietnam_days=vietnam_days,
        stopover_days=stopover_days,
        total_price=total_price,
        legs=[leg1, leg2, leg3],
    )
    itin.deep_links = generate_deep_links(itin)
    return itin


class TestFilters(unittest.TestCase):

    def test_valid_itinerary_passes_all_filters(self):
        itin = create_sample_itinerary()
        res = validate_all_filters(itin)
        self.assertTrue(res.passed, f"Valid itinerary failed filters: {res.reason}")

    # --------------------------------------------------------------------------
    # Middle East Exclusions
    # --------------------------------------------------------------------------

    def test_reject_middle_east_layover(self):
        for me_apt in ["DXB", "DOH", "AUH", "RUH", "JED", "KWI", "BAH", "MCT"]:
            with self.subTest(airport=me_apt):
                itin = create_sample_itinerary(layovers=[me_apt])
                res = validate_middle_east_exclusion(itin)
                self.assertFalse(res.passed)
                self.assertIn("Middle East", res.reason)

    def test_reject_middle_east_airlines(self):
        forbidden_airlines = [
            ("EK", "Emirates"),
            ("QR", "Qatar Airways"),
            ("EY", "Etihad Airways"),
            ("SV", "Saudia"),
            ("GF", "Gulf Air"),
            ("WY", "Oman Air"),
            ("FZ", "Flydubai"),
        ]
        for code, name in forbidden_airlines:
            with self.subTest(airline=name):
                itin = create_sample_itinerary(airline_code=code, airline_name=name)
                res = validate_middle_east_exclusion(itin)
                self.assertFalse(res.passed)
                self.assertIn("forbidden Middle East airline", res.reason)

    def test_is_middle_east_helpers(self):
        self.assertTrue(is_middle_east_airport("DXB"))
        self.assertTrue(is_middle_east_airport("doh"))
        self.assertFalse(is_middle_east_airport("KUL"))
        self.assertFalse(is_middle_east_airport("SIN"))
        self.assertFalse(is_middle_east_airport("HAN"))

        self.assertTrue(is_middle_east_airline("EK", "Emirates"))
        self.assertTrue(is_middle_east_airline("QR", "Qatar Airways"))
        self.assertFalse(is_middle_east_airline("VN", "Vietnam Airlines"))
        self.assertFalse(is_middle_east_airline("SQ", "Singapore Airlines"))

    # --------------------------------------------------------------------------
    # Stopover Restrictions (No BKK / DMK for 3-4 days; SIN is allowed)
    # --------------------------------------------------------------------------

    def test_reject_bangkok_stopovers(self):
        for forbidden_hub in ["BKK", "DMK"]:
            with self.subTest(hub=forbidden_hub):
                itin = create_sample_itinerary(stopover_hub=forbidden_hub)
                res = validate_stopover_rules(itin)
                self.assertFalse(res.passed)
                self.assertIn("strictly forbidden", res.reason)

    def test_allow_singapore_stopover(self):
        itin = create_sample_itinerary(stopover_hub="SIN")
        res = validate_stopover_rules(itin)
        self.assertTrue(res.passed, f"SIN stopover should be allowed: {res.reason}")

    def test_singapore_transit_under_24h_allowed_as_layover(self):
        # Transit in SIN on a flight leg IS permitted
        itin = create_sample_itinerary(stopover_hub="KUL", layovers=["SIN"])
        res = validate_all_filters(itin)
        self.assertTrue(res.passed)

    def test_stopover_duration_must_be_3_to_4_days(self):
        # 2 days -> reject
        itin_short = create_sample_itinerary(stopover_days=2)
        self.assertFalse(validate_stopover_rules(itin_short).passed)

        # 3 days -> pass
        itin_3d = create_sample_itinerary(stopover_days=3)
        self.assertTrue(validate_stopover_rules(itin_3d).passed)

        # 4 days -> pass
        itin_4d = create_sample_itinerary(stopover_days=4)
        self.assertTrue(validate_stopover_rules(itin_4d).passed)

        # 5 days -> reject
        itin_long = create_sample_itinerary(stopover_days=5)
        self.assertFalse(validate_stopover_rules(itin_long).passed)

    # --------------------------------------------------------------------------
    # Vietnam Open-Jaw & Duration
    # --------------------------------------------------------------------------

    def test_vietnam_open_jaw_accepted(self):
        # HAN -> SGN
        itin_north_south = create_sample_itinerary(vietnam_entry="HAN", vietnam_exit="SGN")
        self.assertTrue(validate_vietnam_open_jaw(itin_north_south).passed)

        # SGN -> HAN
        itin_south_north = create_sample_itinerary(vietnam_entry="SGN", vietnam_exit="HAN")
        self.assertTrue(validate_vietnam_open_jaw(itin_south_north).passed)

    def test_vietnam_open_jaw_rejects_same_city(self):
        itin_same = create_sample_itinerary(vietnam_entry="HAN", vietnam_exit="HAN")
        self.assertFalse(validate_vietnam_open_jaw(itin_same).passed)

    def test_vietnam_duration_must_be_12_to_14_days(self):
        # 11 days -> reject
        itin_11 = create_sample_itinerary(vietnam_days=11)
        self.assertFalse(validate_vietnam_open_jaw(itin_11).passed)

        # 12 days -> pass
        itin_12 = create_sample_itinerary(vietnam_days=12)
        self.assertTrue(validate_vietnam_open_jaw(itin_12).passed)

        # 14 days -> pass
        itin_14 = create_sample_itinerary(vietnam_days=14)
        self.assertTrue(validate_vietnam_open_jaw(itin_14).passed)

        # 15 days -> reject
        itin_15 = create_sample_itinerary(vietnam_days=15)
        self.assertFalse(validate_vietnam_open_jaw(itin_15).passed)

    # --------------------------------------------------------------------------
    # Dates & Return Arrival Deadline (<= 2027-08-29)
    # --------------------------------------------------------------------------

    def test_return_arrival_must_be_on_or_before_aug_29_2027(self):
        itin_valid = create_sample_itinerary(return_arrival_date="2027-08-29")
        self.assertTrue(validate_dates_and_airports(itin_valid).passed)

        # Exceeds deadline (Aug 30)
        itin_late = create_sample_itinerary(return_arrival_date="2027-08-30")
        res = validate_dates_and_airports(itin_late)
        self.assertFalse(res.passed)
        self.assertIn("latest deadline", res.reason)

    def test_outbound_must_be_in_august_2027(self):
        itin_july = create_sample_itinerary(outbound_date="2027-07-31")
        self.assertFalse(validate_dates_and_airports(itin_july).passed)

        itin_sept = create_sample_itinerary(outbound_date="2027-09-01")
        self.assertFalse(validate_dates_and_airports(itin_sept).passed)

    # --------------------------------------------------------------------------
    # Price Limits
    # --------------------------------------------------------------------------

    def test_price_filtering(self):
        itin_top = create_sample_itinerary(total_price=740.0)
        self.assertTrue(validate_price_limit(itin_top).passed)
        self.assertTrue(itin_top.is_top_deal)

        itin_max = create_sample_itinerary(total_price=800.0)
        self.assertTrue(validate_price_limit(itin_max).passed)
        self.assertFalse(itin_max.is_top_deal)

        itin_expensive = create_sample_itinerary(total_price=801.0)
        self.assertFalse(validate_price_limit(itin_expensive).passed)

    def test_excluded_airports(self):
        from config import SearchConfig
        cfg_no_vie = SearchConfig(origin_airports=["FRA", "MUC", "STR", "SZG"])
        itin_vie = create_sample_itinerary(origin="VIE")
        res = validate_dates_and_airports(itin_vie, cfg=cfg_no_vie)
        self.assertFalse(res.passed)
        self.assertIn("not in allowed list", res.reason)

        itin_muc = create_sample_itinerary(origin="MUC", return_airport="STR")
        self.assertTrue(validate_dates_and_airports(itin_muc, cfg=cfg_no_vie).passed)

    def test_no_stopover_and_double_stopover_rules(self):
        itin_no_stop = create_sample_itinerary(stopover_hub="", stopover_days=0)
        itin_no_stop.pattern = "NO_STOPOVER"
        self.assertTrue(validate_stopover_rules(itin_no_stop).passed)

        itin_dbl_bkk = create_sample_itinerary(stopover_hub="KUL", stopover_days=3)
        itin_dbl_bkk.pattern = "DOUBLE_STOPOVER"
        itin_dbl_bkk.second_stopover_hub = "BKK"
        itin_dbl_bkk.second_stopover_days = 3
        self.assertFalse(validate_stopover_rules(itin_dbl_bkk).passed)

    def test_leg_chronology_validation(self):
        from engine.filters import validate_leg_chronology

        itin_ok = create_sample_itinerary()
        self.assertTrue(validate_leg_chronology(itin_ok).passed)

        itin_bad = create_sample_itinerary()
        # Make leg 1 arrive after leg 2 departs
        itin_bad.legs[0].arrival_date = "2027-08-12"
        itin_bad.legs[0].arrival_time = "2027-08-12T10:00:00"
        res = validate_leg_chronology(itin_bad)
        self.assertFalse(res.passed)


if __name__ == "__main__":
    unittest.main()
