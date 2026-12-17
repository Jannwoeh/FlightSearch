"""
Abstract Base Provider for flight searching.
"""

from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional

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
        """Search available flights for a single leg on a given date."""
        pass

    @abstractmethod
    def search_multi_city(
        self,
        slices: List[Dict[str, str]],  # [{"origin": "...", "destination": "...", "date": "..."}]
    ) -> List[Itinerary]:
        """Search an entire multi-city itinerary directly if supported by the provider."""
        pass
