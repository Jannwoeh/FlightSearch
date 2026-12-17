"""
Deep-Link generator for Multi-City itineraries.
Generates pre-filled, clickable search links for Google Flights (Multi-City & Einzelflüge),
Kayak, and Skyscanner.
"""

from datetime import date
from typing import Dict
import urllib.parse

from database.models import Itinerary


def generate_deep_links(itinerary: Itinerary) -> Dict[str, str]:
    """
    Generates search links for Google Flights, Kayak, Skyscanner,
    plus individual leg links for self-transfer combinations.
    """
    legs = itinerary.legs
    if len(legs) < 3:
        return {}

    leg1 = legs[0]
    leg2 = legs[1]
    leg3 = legs[2]

    # 1. Google Flights Multi-City
    gf_query = (
        f"Multi-city flights from {leg1.origin} to {leg1.destination} on {leg1.departure_date}, "
        f"{leg2.origin} to {leg2.destination} on {leg2.departure_date}, "
        f"{leg3.origin} to {leg3.destination} on {leg3.departure_date}"
    )
    encoded_gf = urllib.parse.quote(gf_query)
    google_flights_url = f"https://www.google.com/travel/flights?q={encoded_gf}&curr=EUR"

    # Individual Leg Links (critical when combining low-cost carriers like Scoot + AirAsia)
    leg1_url = f"https://www.google.com/travel/flights?q=Hinflug%20von%20{leg1.origin}%20nach%20{leg1.destination}%20am%20{leg1.departure_date}&curr=EUR"
    leg2_url = f"https://www.google.com/travel/flights?q=Hinflug%20von%20{leg2.origin}%20nach%20{leg2.destination}%20am%20{leg2.departure_date}&curr=EUR"
    leg3_url = f"https://www.google.com/travel/flights?q=Hinflug%20von%20{leg3.origin}%20nach%20{leg3.destination}%20am%20{leg3.departure_date}&curr=EUR"

    # 2. Kayak Multi-City Link (supports multi-airline self-transfer)
    kayak_url = (
        f"https://www.kayak.de/flights/"
        f"{leg1.origin}-{leg1.destination}/{leg1.departure_date}/"
        f"{leg2.origin}-{leg2.destination}/{leg2.departure_date}/"
        f"{leg3.origin}-{leg3.destination}/{leg3.departure_date}"
        f"?sort=bestflight_a"
    )

    # 3. Skyscanner Multi-City Link
    def to_yymmdd(iso_date: str) -> str:
        d = date.fromisoformat(iso_date)
        return d.strftime("%y%m%d")

    skyscanner_url = (
        f"https://www.skyscanner.de/transport/flights/"
        f"{leg1.origin.lower()}/{leg1.destination.lower()}/{to_yymmdd(leg1.departure_date)}/"
        f"{leg2.origin.lower()}/{leg2.destination.lower()}/{to_yymmdd(leg2.departure_date)}/"
        f"{leg3.origin.lower()}/{leg3.destination.lower()}/{to_yymmdd(leg3.departure_date)}/"
    )

    return {
        "google_flights": google_flights_url,
        "google_flights_leg1": leg1_url,
        "google_flights_leg2": leg2_url,
        "google_flights_leg3": leg3_url,
        "kayak": kayak_url,
        "skyscanner": skyscanner_url,
    }
