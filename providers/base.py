"""
Abstract Base Provider for flight searching.
"""

from abc import ABC, abstractmethod
from typing import List, Dict, Optional

from database.models import FlightLeg, Itinerary


class FlightProvider(ABC):
    """Base class for all flight search providers."""

    @abstractmethod
    def search_leg(
        self,
        origin: str,
        destination: str,
        departure_date: str,  # YYYY-MM-DD
    ) -> List[FlightLeg]:
        """Search available flights for a single one-way leg on a given date."""
        pass

    @abstractmethod
    def search_multi_city(
        self,
        slices: List[Dict[str, str]],  # [{"origin": "...", "destination": "...", "date": "..."}]
    ) -> List[Itinerary]:
        """Search an entire multi-city itinerary directly if supported by the provider."""
        pass

    def search_roundtrip(
        self,
        origin: str,
        destination: str,
        outbound_date: str,
        return_date: str,
    ) -> Optional[float]:
        """
        Return the cheapest policy-compliant round-trip total fare (EUR) for
        origin <-> destination on (outbound_date, return_date), or None if unsupported.
        """
        return None

    def search_multi_city_price(
        self,
        slices: List[Dict[str, str]],
    ) -> Optional[float]:
        """
        Return the cheapest policy-compliant combined multi-city fare (EUR) for the
        given slices, or None if unsupported.
        """
        itineraries = self.search_multi_city(slices)
        if not itineraries:
            return None
        return min(i.total_price for i in itineraries)
