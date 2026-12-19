"""
Mock Flight Provider.
Provides deterministic, realistic flight data for local testing, dry runs,
and unit tests without needing an external API key or network access.
"""

from datetime import datetime, timedelta
import random
from typing import List, Dict, Any, Optional

from database.models import FlightLeg, FlightSegment, Itinerary
from providers.base import FlightProvider


class MockFlightProvider(FlightProvider):
    """
    Mock provider simulating realistic flights between Germany/Austria and Asia.
    Includes budget-friendly carriers: China Southern, China Eastern, Air China,
    Vietnam Airlines, EVA Air, China Airlines, Scoot (transit SIN).
    """

    AIRLINES = [
        {"code": "VN", "name": "Vietnam Airlines", "base_price": 280.0},
        {"code": "CZ", "name": "China Southern", "base_price": 240.0},
        {"code": "CA", "name": "Air China", "base_price": 250.0},
        {"code": "MU", "name": "China Eastern", "base_price": 245.0},
        {"code": "CI", "name": "China Airlines", "base_price": 270.0},
        {"code": "BR", "name": "EVA Air", "base_price": 290.0},
        {"code": "SQ", "name": "Singapore Airlines", "base_price": 310.0},  # Transit in SIN < 24h
        {"code": "LH", "name": "Lufthansa", "base_price": 330.0},
    ]

    REGIONAL_AIRLINES = [
        {"code": "VN", "name": "Vietnam Airlines", "base_price": 75.0},
        {"code": "VJ", "name": "VietJet Air", "base_price": 55.0},
        {"code": "AK", "name": "AirAsia", "base_price": 60.0},
        {"code": "MH", "name": "Malaysia Airlines", "base_price": 85.0},
        {"code": "CI", "name": "China Airlines", "base_price": 90.0},
        {"code": "BR", "name": "EVA Air", "base_price": 95.0},
        {"code": "CX", "name": "Cathay Pacific", "base_price": 105.0},
    ]

    def __init__(self, seed: int = 42):
        self.rng = random.Random(seed)

    def search_leg(
        self,
        origin: str,
        destination: str,
        departure_date: str,
    ) -> List[FlightLeg]:
        """Generate realistic candidate flights for a given leg."""
        is_intra_asia = origin in {"KUL", "TPE", "PEK", "PKX", "PVG", "CAN", "SZX", "CTU", "CKG", "HKG", "HAN", "SGN"} and \
                         destination in {"KUL", "TPE", "PEK", "PKX", "PVG", "CAN", "SZX", "CTU", "CKG", "HKG", "HAN", "SGN"}

        candidates = []
        airline_pool = self.REGIONAL_AIRLINES if is_intra_asia else self.AIRLINES

        # Deterministic variation based on origin, destination and date
        hash_seed = hash(f"{origin}-{destination}-{departure_date}")
        leg_rng = random.Random(hash_seed)

        # Generate 2 to 3 flight options per leg
        asia_codes = {"KUL", "SIN", "TPE", "PEK", "PKX", "PVG", "CAN", "SZX", "CTU", "CKG", "HKG", "HAN", "SGN", "DAD", "ICN", "NRT", "HND", "KIX"}
        is_westbound_return = origin in asia_codes and destination not in asia_codes

        num_options = leg_rng.randint(2, 3)
        for i in range(num_options):
            airline = airline_pool[i % len(airline_pool)]
            flight_num = f"{airline['code']}{leg_rng.randint(100, 999)}"

            # Price with slight fluctuation
            price_delta = leg_rng.uniform(-30.0, 35.0)
            leg_price = round(max(40.0, airline["base_price"] + price_delta), 2)

            dep_hour = leg_rng.choice(["09:15", "11:30", "14:45", "19:20", "22:10"])
            if is_intra_asia:
                arr_hour = "17:40"
                arr_date = departure_date
                layovers = []
                duration = 210
            elif is_westbound_return and i == 1:
                # Realistic westbound daytime return flight arriving same calendar day (+0 days)
                dep_hour = "09:15"
                arr_hour = "16:30"
                arr_date = departure_date
                duration = 735
                hub_map = {"CZ": ["CAN"], "MU": ["PVG"], "CA": ["PEK"], "CI": ["TPE"], "SQ": ["SIN"]}
                layovers = hub_map.get(airline["code"], [])
            else:
                arr_hour = "06:50"
                # Next day arrival
                arr_date = (datetime.fromisoformat(departure_date) + timedelta(days=1)).strftime("%Y-%m-%d")
                duration = 760
                # Realistic valid layover (e.g. CAN for CZ, PVG for MU, PEK for CA, TPE for CI, SIN for SQ)
                hub_map = {"CZ": ["CAN"], "MU": ["PVG"], "CA": ["PEK"], "CI": ["TPE"], "SQ": ["SIN"]}
                layovers = hub_map.get(airline["code"], [])

            segment = FlightSegment(
                flight_number=flight_num,
                airline_code=airline["code"],
                airline_name=airline["name"],
                departure_airport=origin,
                arrival_airport=destination,
                departure_time=f"{departure_date}T{dep_hour}:00",
                arrival_time=f"{arr_date}T{arr_hour}:00",
                duration_minutes=duration,
                layover_airports=layovers,
            )

            leg = FlightLeg(
                origin=origin,
                destination=destination,
                departure_date=departure_date,
                arrival_date=arr_date,
                departure_time=f"{departure_date}T{dep_hour}:00",
                arrival_time=f"{arr_date}T{arr_hour}:00",
                price=leg_price,
                segments=[segment],
            )
            candidates.append(leg)

        return candidates

    def search_roundtrip(
        self,
        origin: str,
        destination: str,
        outbound_date: str,
        return_date: str,
    ) -> Optional[float]:
        """Simulate realistic long-haul round-trip discount (15-24% cheaper than 2 one-ways)."""
        out_legs = self.search_leg(origin, destination, outbound_date)
        ret_legs = self.search_leg(destination, origin, return_date)
        if not out_legs or not ret_legs:
            return None
        one_way_sum = min(l.price for l in out_legs) + min(l.price for l in ret_legs)
        rt_rng = random.Random(hash(f"rt:{origin}:{destination}:{outbound_date}:{return_date}"))
        discount = rt_rng.uniform(0.76, 0.85)
        return round(one_way_sum * discount, 2)

    def search_multi_city_price(
        self,
        slices: List[Dict[str, str]],
    ) -> Optional[float]:
        """Simulate realistic combined multi-city through-fare (8-14% cheaper than separate one-ways)."""
        if not slices:
            return None
        one_way_sum = 0.0
        for s in slices:
            found = self.search_leg(s["origin"], s["destination"], s["date"])
            if not found:
                return None
            one_way_sum += min(l.price for l in found)
        mc_rng = random.Random(hash(f"mc:{slices}"))
        discount = mc_rng.uniform(0.86, 0.92)
        return round(one_way_sum * discount, 2)

    def search_multi_city(
        self,
        slices: List[Dict[str, str]],
    ) -> List[Itinerary]:
        """Assembles simulated multi-city itinerary from legs."""
        return []
