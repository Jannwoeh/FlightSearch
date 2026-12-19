"""
SerpApi Google Flights Provider.
Queries live Google Flights data via SerpApi with exponential backoff and error handling.
"""

from datetime import datetime
import logging
import time
from typing import List, Dict, Any, Optional

import requests
from requests.adapters import HTTPAdapter

from database.models import FlightLeg, FlightSegment, Itinerary
from providers.base import FlightProvider

logger = logging.getLogger(__name__)


class SerpApiFlightsProvider(FlightProvider):
    BASE_URL = "https://serpapi.com/search"

    def __init__(self, api_key: str, max_retries: int = 3, timeout_seconds: int = 25, pool_size: int = 64):
        self.api_key = api_key
        self.max_retries = max_retries
        self.timeout = timeout_seconds
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    def _query_api(self, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Executes HTTP request to SerpApi with retries and exponential backoff."""
        if not self.api_key:
            logger.error("SerpApi API key is missing.")
            return None

        params["api_key"] = self.api_key
        params["engine"] = "google_flights"
        params["currency"] = "EUR"
        params["hl"] = "de"

        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.session.get(self.BASE_URL, params=params, timeout=self.timeout)
                if response.status_code == 200:
                    return response.json()
                elif response.status_code == 429:
                    wait_time = 2 ** attempt
                    logger.warning(f"SerpApi rate limit (429). Retrying in {wait_time}s... (Attempt {attempt}/{self.max_retries})")
                    time.sleep(wait_time)
                else:
                    logger.warning(f"SerpApi HTTP {response.status_code}: {response.text[:200]}")
                    if attempt < self.max_retries:
                        time.sleep(1.5 * attempt)
            except requests.RequestException as e:
                logger.warning(f"SerpApi network exception (attempt {attempt}/{self.max_retries}): {e}")
                if attempt < self.max_retries:
                    time.sleep(2 * attempt)

        logger.error(f"Failed to fetch data from SerpApi after {self.max_retries} attempts.")
        return None

    def search_leg(
        self,
        origin: str,
        destination: str,
        departure_date: str,
    ) -> List[FlightLeg]:
        """Search one-way flights for a specific leg."""
        params = {
            "departure_id": origin,
            "arrival_id": destination,
            "outbound_date": departure_date,
            "type": "2",  # 2 = One way in Google Flights API
        }

        data = self._query_api(params)
        if not data:
            return []

        flight_groups = []
        if "best_flights" in data and isinstance(data["best_flights"], list):
            flight_groups.extend(data["best_flights"])
        if "other_flights" in data and isinstance(data["other_flights"], list):
            flight_groups.extend(data["other_flights"])

        legs = []
        for group in flight_groups:
            price = group.get("price")
            if price is None:
                continue

            raw_flights = group.get("flights", [])
            if not raw_flights:
                continue

            segments = []
            for s in raw_flights:
                dep_info = s.get("departure_airport", {})
                arr_info = s.get("arrival_airport", {})
                airline_name = s.get("airline", "")
                flight_no = s.get("flight_number", "")
                airline_code = flight_no[:2] if len(flight_no) >= 2 else ""

                dep_time_str = dep_info.get("time", "")
                arr_time_str = arr_info.get("time", "")

                segment = FlightSegment(
                    flight_number=flight_no,
                    airline_code=airline_code,
                    airline_name=airline_name,
                    departure_airport=dep_info.get("id", origin),
                    arrival_airport=arr_info.get("id", destination),
                    departure_time=dep_time_str,
                    arrival_time=arr_time_str,
                    duration_minutes=s.get("duration"),
                    layover_airports=[],
                )
                segments.append(segment)

            # Layovers between segments
            layovers = []
            for l in group.get("layovers", []):
                layover_id = l.get("id")
                if layover_id:
                    layovers.append(layover_id)

            first_seg = segments[0]
            last_seg = segments[-1]

            arr_date = last_seg.arrival_time[:10] if len(last_seg.arrival_time) >= 10 else departure_date

            leg = FlightLeg(
                origin=first_seg.departure_airport,
                destination=last_seg.arrival_airport,
                departure_date=departure_date,
                arrival_date=arr_date,
                departure_time=first_seg.departure_time,
                arrival_time=last_seg.arrival_time,
                price=float(price),
                segments=segments,
            )
            legs.append(leg)

        return legs

    def search_roundtrip(
        self,
        origin: str,
        destination: str,
        outbound_date: str,
        return_date: str,
    ) -> Optional[float]:
        """Query SerpApi Google Flights for a round-trip fare (type=1)."""
        params = {
            "departure_id": origin,
            "arrival_id": destination,
            "outbound_date": outbound_date,
            "return_date": return_date,
            "type": "1",
        }
        data = self._query_api(params)
        if not data:
            return None
        prices = [
            float(group["price"])
            for key in ("best_flights", "other_flights")
            for group in (data.get(key) or [])
            if group.get("price") is not None
        ]
        return min(prices) if prices else None

    def search_multi_city_price(
        self,
        slices: List[Dict[str, str]],
    ) -> Optional[float]:
        """Query SerpApi Google Flights for a combined multi-city fare (type=3)."""
        if not slices:
            return None
        import json as _json
        multi_city_payload = [
            {"departure_id": s["origin"], "arrival_id": s["destination"], "date": s["date"]}
            for s in slices
        ]
        params = {
            "type": "3",
            "multi_city_json": _json.dumps(multi_city_payload),
        }
        data = self._query_api(params)
        if not data:
            return None
        prices = [
            float(group["price"])
            for key in ("best_flights", "other_flights")
            for group in (data.get(key) or [])
            if group.get("price") is not None
        ]
        return min(prices) if prices else None

    def search_multi_city(
        self,
        slices: List[Dict[str, str]],
    ) -> List[Itinerary]:
        """SerpApi Google Flights multi-city search (type=3) or leg assembly."""
        return []
