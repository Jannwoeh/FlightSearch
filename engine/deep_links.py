"""
Deep-Link generator for 2-leg, 3-leg, and 4-leg Multi-City & Open-Jaw itineraries.
Generates pre-filled, clickable search links for Google Flights (Multi-City, Round-Trip
& Individual Legs), Kayak, and Skyscanner.
"""

from datetime import date
from typing import Dict
import urllib.parse

from database.models import Itinerary


def generate_deep_links(itinerary: Itinerary) -> Dict[str, str]:
    """
    Generates search links for Google Flights, Kayak, Skyscanner,
    plus individual leg links (and optional round-trip outer link) for self-transfer combinations.
    """
    legs = itinerary.legs
    if len(legs) < 2:
        return {}

    # 1. Google Flights Multi-City (or Round-Trip for 2-leg symmetric)
    slice_parts = [f"{leg.origin} to {leg.destination} on {leg.departure_date}" for leg in legs]
    gf_query = "Multi-city flights from " + ", ".join(slice_parts)
    encoded_gf = urllib.parse.quote(gf_query)
    google_flights_url = f"https://www.google.com/travel/flights?q={encoded_gf}&curr=EUR"

    links: Dict[str, str] = {
        "google_flights": google_flights_url,
    }

    # Individual Leg Links (critical when combining low-cost carriers or hub round-trips)
    for idx, leg in enumerate(legs, start=1):
        links[f"google_flights_leg{idx}"] = (
            f"https://www.google.com/travel/flights?"
            f"q=Hinflug%20von%20{leg.origin}%20nach%20{leg.destination}%20am%20{leg.departure_date}&curr=EUR"
        )

    # Optional symmetric outer Round-Trip link (e.g. HUB_ROUNDTRIP or symmetric NO_STOPOVER)
    first_leg, last_leg = legs[0], legs[-1]
    if first_leg.origin == last_leg.destination and first_leg.destination == last_leg.origin:
        rt_q = urllib.parse.quote(
            f"Hin- und Rückflug von {first_leg.origin} nach {first_leg.destination} "
            f"vom {first_leg.departure_date} bis {last_leg.departure_date}"
        )
        links["google_flights_roundtrip"] = f"https://www.google.com/travel/flights?q={rt_q}&curr=EUR"

    # 2. Kayak Multi-City Link (supports multi-airline self-transfer across 2/3/4 legs)
    kayak_slices = "/".join(f"{leg.origin}-{leg.destination}/{leg.departure_date}" for leg in legs)
    links["kayak"] = f"https://www.kayak.de/flights/{kayak_slices}?sort=bestflight_a"

    # 3. Skyscanner Multi-City Link
    def to_yymmdd(iso_date: str) -> str:
        return date.fromisoformat(iso_date).strftime("%y%m%d")

    sky_slices = "/".join(
        f"{leg.origin.lower()}/{leg.destination.lower()}/{to_yymmdd(leg.departure_date)}"
        for leg in legs
    )
    links["skyscanner"] = f"https://www.skyscanner.de/transport/flights/{sky_slices}/"

    return links
