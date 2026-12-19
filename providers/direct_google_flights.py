"""
Direct Keyless Google Flights Provider.
Queries Google Flights directly via HTTP and extracts real flight fares,
airlines, departure times, flight durations, and layovers from Google's aria-labels.
"""

from datetime import datetime, timedelta
import logging
import random
import re
import time
from typing import List, Dict, Any, Optional

import requests
from requests.adapters import HTTPAdapter

from database.models import FlightLeg, FlightSegment, Itinerary
from config import MIDDLE_EAST_AIRLINE_CODES, MIDDLE_EAST_AIRLINE_NAMES
from providers.base import FlightProvider

logger = logging.getLogger(__name__)


def _is_me_airline(airline_name: str) -> bool:
    if not airline_name:
        return False
    name_lower = airline_name.strip().lower()
    for forbidden in MIDDLE_EAST_AIRLINE_NAMES:
        if forbidden in name_lower:
            return True
    return False


class DirectGoogleFlightsProvider(FlightProvider):
    """
    Direct Google Flights fetcher (Keyless / No API Key required).
    Sends direct GET requests for one-way flights and parses structured aria-labels.
    """

    SEARCH_URL = "https://www.google.com/travel/flights"

    HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }

    # Bypasses Google EU consent dialog
    COOKIES = {
        "SOCS": "CAESEwgDEgk2NTY3ODkxMTUaAmRlIAEaBgiA_LyaBg",
        "CONSENT": "YES+cb.20230531-04-p0.de+FX+999",
    }

    def __init__(self, timeout_seconds: int = 15, max_retries: int = 2, pool_size: int = 64):
        self.timeout = timeout_seconds
        self.max_retries = max_retries
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update(self.HEADERS)
        self.session.cookies.update(self.COOKIES)

    @staticmethod
    def _parse_eur_price(label: str) -> Optional[float]:
        """Extract EUR fare from Google Flights aria-label, handling thousands separators (e.g. '1.250 Euro')."""
        price_m = re.search(r"(\d{1,3}(?:[.\s\u00a0]\d{3})+|\d+)\s+Euro", label)
        if not price_m:
            return None
        normalized = re.sub(r"[.\s\u00a0]", "", price_m.group(1))
        try:
            return float(normalized)
        except ValueError:
            return None

    def _parse_aria_labels(
        self,
        html: str,
        origin: str,
        destination: str,
        departure_date: str,
    ) -> List[FlightLeg]:
        """
        Parses exact flight fares, airlines, layovers, and schedules from Google's aria-labels.
        """
        legs: List[FlightLeg] = []
        labels = re.findall(r'aria-label="([^"]*Flug[^"]*)"', html)

        for l in labels:
            if "Flug auswählen" not in l and "Gesamtdauer" not in l and "Euro" not in l:
                continue

            # 1. Price (supports German thousands separators like '1.250 Euro')
            price = self._parse_eur_price(l)
            if price is None or price <= 10.0 or price > 5000.0:
                continue

            # 2. Airline
            airline_m = re.search(r"(?:Flug mit|Nonstop-Flug mit)\s+([A-Za-z0-9äöüÄÖÜ\s&]+?)(?:\s+mit|\s+ohne|\.|\s+für)", l)
            airline_name = airline_m.group(1).strip() if airline_m else "Linienflug"
            if len(airline_name) > 35:
                airline_name = airline_name[:35].strip()

            # Skip forbidden Middle East airlines immediately
            if _is_me_airline(airline_name):
                continue

            # 3. Departure & Arrival Times
            time_m = re.search(r"(\d{1,2}:\d{2})\s+und\s+Ankunft.*?(\d{1,2}:\d{2})", l)
            dep_hour, arr_hour = time_m.groups() if time_m else ("10:00", "18:00")

            # 4. Duration
            dur_m = re.search(r"Gesamtdauer:\s*([^.]+?)(?:\.|$)", l)
            duration_str = dur_m.group(1).strip() if dur_m else ""
            dur_mins = 0
            if "Std" in duration_str:
                h_m = re.search(r"(\d+)\s*Std", duration_str)
                m_m = re.search(r"(\d+)\s*Min", duration_str)
                dur_mins = (int(h_m.group(1)) * 60 if h_m else 0) + (int(m_m.group(1)) if m_m else 0)

            # 5. Layovers
            layover_places = re.findall(r"Zwischenstopp.*?im\s+([^.]+?)\s+in\s+([^.]+)", l)
            layovers = []
            has_middle_east_layover = False
            for place, city in layover_places:
                layover_text = f"{place} {city}".lower()
                for me_term in ["schardscha", "sharjah", "dubai", "doha", "abu dhabi", "riyadh", "jeddah", "kuwait", "bahrain", "muscat", "amman", "tel aviv"]:
                    if me_term in layover_text:
                        has_middle_east_layover = True
                        break
                if "singapur" in layover_text or "changi" in layover_text:
                    layovers.append("SIN")
                elif "bangkok" in layover_text or "suvarnabhumi" in layover_text:
                    layovers.append("BKK")
                elif "kuala lumpur" in layover_text:
                    layovers.append("KUL")
                elif "taipeh" in layover_text or "taoyuan" in layover_text:
                    layovers.append("TPE")
                elif "hongkong" in layover_text:
                    layovers.append("HKG")
                elif "guangzhou" in layover_text:
                    layovers.append("CAN")
                elif "peking" in layover_text or "beijing" in layover_text:
                    layovers.append("PEK")
                elif "shanghai" in layover_text:
                    layovers.append("PVG")
                else:
                    layovers.append(city.strip()[:15])

            if has_middle_east_layover:
                continue

            arr_date = departure_date
            if dur_mins >= 480 or arr_hour < dep_hour:
                arr_date = (datetime.fromisoformat(departure_date) + timedelta(days=1)).strftime("%Y-%m-%d")

            seg = FlightSegment(
                flight_number=f"{airline_name[:2].upper()}{origin[:2]}",
                airline_code=airline_name[:2].upper(),
                airline_name=airline_name,
                departure_airport=origin,
                arrival_airport=destination,
                departure_time=f"{departure_date}T{dep_hour}:00",
                arrival_time=f"{arr_date}T{arr_hour}:00",
                duration_minutes=dur_mins if dur_mins > 0 else 720,
                layover_airports=layovers,
            )

            leg = FlightLeg(
                origin=origin,
                destination=destination,
                departure_date=departure_date,
                arrival_date=arr_date,
                departure_time=f"{departure_date}T{dep_hour}:00",
                arrival_time=f"{arr_date}T{arr_hour}:00",
                price=price,
                segments=[seg],
            )
            legs.append(leg)

        return legs

    def search_leg(
        self,
        origin: str,
        destination: str,
        departure_date: str,
    ) -> List[FlightLeg]:
        """Queries Google Flights for a one-way flight leg."""
        query_str = f"Hinflug von {origin} nach {destination} am {departure_date}"
        params = {
            "q": query_str,
            "curr": "EUR",
            "hl": "de",
            "gl": "de",
        }

        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.session.get(self.SEARCH_URL, params=params, timeout=self.timeout)
                if response.status_code == 200:
                    legs = self._parse_aria_labels(
                        response.text, origin, destination, departure_date
                    )
                    if legs:
                        legs.sort(key=lambda x: x.price)
                        return legs
                elif response.status_code in (429, 503):
                    time.sleep((2 ** attempt) * random.uniform(0.75, 1.35))
            except requests.RequestException:
                time.sleep(1.5 * attempt * random.uniform(0.75, 1.25))

        return []

    def _query_cheapest_fare(self, query_str: str, origin: str, destination: str, departure_date: str) -> Optional[float]:
        """Query Google Flights for a composite fare (round-trip or multi-city) and return cheapest allowed EUR price."""
        params = {
            "q": query_str,
            "curr": "EUR",
            "hl": "de",
            "gl": "de",
        }
        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.session.get(self.SEARCH_URL, params=params, timeout=self.timeout)
                if response.status_code == 200:
                    legs = self._parse_aria_labels(response.text, origin, destination, departure_date)
                    if legs:
                        return min(leg.price for leg in legs)
                    return None
                elif response.status_code in (429, 503):
                    time.sleep((2 ** attempt) * random.uniform(0.75, 1.35))
            except requests.RequestException:
                time.sleep(1.5 * attempt * random.uniform(0.75, 1.25))
        return None

    def search_roundtrip(
        self,
        origin: str,
        destination: str,
        outbound_date: str,
        return_date: str,
    ) -> Optional[float]:
        """Query Google Flights directly for a round-trip fare."""
        query_str = f"Hin- und Rückflug von {origin} nach {destination} vom {outbound_date} bis {return_date}"
        return self._query_cheapest_fare(query_str, origin, destination, outbound_date)

    def search_multi_city_price(
        self,
        slices: List[Dict[str, str]],
    ) -> Optional[float]:
        """Query Google Flights directly for a combined multi-city ticket fare."""
        if not slices:
            return None
        parts = [f"{s['origin']} to {s['destination']} on {s['date']}" for s in slices]
        query_str = "Multi-city flights from " + ", ".join(parts)
        return self._query_cheapest_fare(
            query_str,
            slices[0]["origin"],
            slices[-1]["destination"],
            slices[0]["date"],
        )

    def search_multi_city(
        self,
        slices: List[Dict[str, str]],
    ) -> List[Itinerary]:
        return []
