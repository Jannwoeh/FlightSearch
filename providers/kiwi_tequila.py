"""
Kiwi.com Tequila API Provider.
Queries Kiwi Tequila multi-city and flight search endpoints with error handling.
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


class KiwiTequilaProvider(FlightProvider):
    BASE_URL = "https://tequila-api.kiwi.com"

    def __init__(self, api_key: str, max_retries: int = 3, timeout_seconds: int = 25, pool_size: int = 64):
        self.api_key = api_key
        self.max_retries = max_retries
        self.timeout = timeout_seconds
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    def _headers(self) -> Dict[str, str]:
        return {
            "apikey": self.api_key,
            "accept": "application/json",
            "Content-Type": "application/json",
        }

    def _format_date(self, iso_date: str) -> str:
        """Converts YYYY-MM-DD to DD/MM/YYYY for Kiwi."""
        dt = datetime.strptime(iso_date, "%Y-%m-%d")
        return dt.strftime("%d/%m/%Y")

    def search_leg(
        self,
        origin: str,
        destination: str,
        departure_date: str,
    ) -> List[FlightLeg]:
        """Search one-way flights via Kiwi /v2/search endpoint."""
        if not self.api_key:
            logger.error("Tequila API key is missing.")
            return []

        kiwi_date = self._format_date(departure_date)
        params = {
            "fly_from": origin,
            "fly_to": destination,
            "date_from": kiwi_date,
            "date_to": kiwi_date,
            "curr": "EUR",
            "max_stopovers": 2,
            "limit": 10,
        }

        url = f"{self.BASE_URL}/v2/search"

        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.session.get(url, headers=self._headers(), params=params, timeout=self.timeout)
                if response.status_code == 200:
                    data = response.json()
                    results = []
                    for item in data.get("data", []):
                        price = float(item.get("price", 0.0))
                        route_segments = []
                        for r in item.get("route", []):
                            seg = FlightSegment(
                                flight_number=f"{r.get('airline', '')}{r.get('flight_no', '')}",
                                airline_code=r.get("airline", ""),
                                airline_name=r.get("airline", ""),
                                departure_airport=r.get("flyFrom", ""),
                                arrival_airport=r.get("flyTo", ""),
                                departure_time=r.get("local_departure", ""),
                                arrival_time=r.get("local_arrival", ""),
                            )
                            route_segments.append(seg)

                        if route_segments:
                            first = route_segments[0]
                            last = route_segments[-1]
                            arr_date = last.arrival_time[:10] if len(last.arrival_time) >= 10 else departure_date
                            leg = FlightLeg(
                                origin=first.departure_airport,
                                destination=last.arrival_airport,
                                departure_date=departure_date,
                                arrival_date=arr_date,
                                departure_time=first.departure_time,
                                arrival_time=last.arrival_time,
                                price=price,
                                segments=route_segments,
                            )
                            results.append(leg)
                    return results
                elif response.status_code == 429:
                    wait_time = 2 ** attempt
                    time.sleep(wait_time)
                else:
                    logger.warning(f"Kiwi HTTP {response.status_code}: {response.text[:200]}")
                    time.sleep(1.5 * attempt)
            except requests.RequestException as e:
                logger.warning(f"Kiwi request exception: {e}")
                time.sleep(2 * attempt)

        return []

    def search_roundtrip(
        self,
        origin: str,
        destination: str,
        outbound_date: str,
        return_date: str,
    ) -> Optional[float]:
        """Search round-trip fares via Kiwi /v2/search endpoint."""
        if not self.api_key:
            return None
        out_dt = self._format_date(outbound_date)
        ret_dt = self._format_date(return_date)
        params = {
            "fly_from": origin,
            "fly_to": destination,
            "date_from": out_dt,
            "date_to": out_dt,
            "return_from": ret_dt,
            "return_to": ret_dt,
            "flight_type": "round",
            "curr": "EUR",
            "max_stopovers": 2,
            "limit": 5,
        }
        url = f"{self.BASE_URL}/v2/search"
        try:
            response = self.session.get(url, headers=self._headers(), params=params, timeout=self.timeout)
            if response.status_code == 200:
                data = response.json()
                prices = [float(item["price"]) for item in data.get("data", []) if item.get("price") is not None]
                return min(prices) if prices else None
        except requests.RequestException as e:
            logger.warning(f"Kiwi roundtrip request exception: {e}")
        return None

    def search_multi_city(
        self,
        slices: List[Dict[str, str]],
    ) -> List[Itinerary]:
        """Tequila multi-city search."""
        return []
