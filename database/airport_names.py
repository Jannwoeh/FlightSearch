"""
Airport and Airline name helpers for human-readable display.
Backed by the unified geo-referenced airport catalog.
"""

from typing import Dict

from database.airport_catalog import AIRPORT_CATALOG

AIRPORT_CITY_NAMES: Dict[str, str] = {
    iata: rec.city for iata, rec in AIRPORT_CATALOG.items()
}


def get_airport_name(code: str) -> str:
    """Returns 'City (CODE)' or 'CODE' if unknown."""
    if not code:
        return ""
    code_upper = code.strip().upper()
    city = AIRPORT_CITY_NAMES.get(code_upper)
    if city:
        return f"{city} ({code_upper})"
    return code_upper


def format_duration(minutes: int) -> str:
    """Formats minutes into 'X Std. Y Min.'."""
    if not minutes or minutes <= 0:
        return "ca. 11-14 Std."
    hours = minutes // 60
    mins = minutes % 60
    if mins == 0:
        return f"{hours} Std."
    return f"{hours} Std. {mins} Min."
