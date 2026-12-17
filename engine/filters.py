"""
Strict filters and validators for the FlightSearch pipeline.
Enforces Middle East exclusion, forbidden stopovers, duration limits, and date boundaries.
"""

from datetime import date
import logging
from typing import Tuple, Optional, List

from config import (
    MIDDLE_EAST_AIRPORTS,
    MIDDLE_EAST_AIRLINE_CODES,
    MIDDLE_EAST_AIRLINE_NAMES,
    FORBIDDEN_STOPOVER_AIRPORTS,
    config,
    SearchConfig,
)
from database.models import Itinerary, FlightLeg, FlightSegment

logger = logging.getLogger(__name__)


class FilterResult:
    def __init__(self, passed: bool, reason: str = ""):
        self.passed = passed
        self.reason = reason

    def __bool__(self) -> bool:
        return self.passed

    def __repr__(self) -> str:
        return f"<FilterResult passed={self.passed} reason='{self.reason}'>"


def is_middle_east_airport(airport_code: str) -> bool:
    """Check if an airport code belongs to the Middle East blocklist."""
    if not airport_code:
        return False
    return airport_code.strip().upper() in MIDDLE_EAST_AIRPORTS


def is_middle_east_airline(airline_code: str, airline_name: str = "") -> bool:
    """Check if an airline code or name belongs to Middle East / Gulf carriers."""
    if airline_code and airline_code.strip().upper() in MIDDLE_EAST_AIRLINE_CODES:
        return True
    if airline_name:
        name_lower = airline_name.strip().lower()
        for forbidden in MIDDLE_EAST_AIRLINE_NAMES:
            if forbidden in name_lower:
                return True
    return False


def validate_middle_east_exclusion(itinerary: Itinerary) -> FilterResult:
    """
    STRICT Middle East exclusion check:
    Ensures that NO flight segment touches a Middle East airport or airline.
    """
    for leg_idx, leg in enumerate(itinerary.legs, start=1):
        if is_middle_east_airport(leg.origin):
            return FilterResult(False, f"Leg {leg_idx} origin '{leg.origin}' is in the Middle East")
        if is_middle_east_airport(leg.destination):
            return FilterResult(False, f"Leg {leg_idx} destination '{leg.destination}' is in the Middle East")

        for stop in leg.layover_airports:
            if is_middle_east_airport(stop):
                return FilterResult(False, f"Leg {leg_idx} layover '{stop}' is in the Middle East")

        for seg_idx, seg in enumerate(leg.segments, start=1):
            if is_middle_east_airport(seg.departure_airport):
                return FilterResult(
                    False,
                    f"Leg {leg_idx} Segment {seg_idx} departure airport '{seg.departure_airport}' is in the Middle East"
                )
            if is_middle_east_airport(seg.arrival_airport):
                return FilterResult(
                    False,
                    f"Leg {leg_idx} Segment {seg_idx} arrival airport '{seg.arrival_airport}' is in the Middle East"
                )
            for stop in seg.layover_airports:
                if is_middle_east_airport(stop):
                    return FilterResult(
                        False,
                        f"Leg {leg_idx} Segment {seg_idx} intermediate stop '{stop}' is in the Middle East"
                    )

            if is_middle_east_airline(seg.airline_code, seg.airline_name):
                return FilterResult(
                    False,
                    f"Leg {leg_idx} Segment {seg_idx} operates with forbidden Middle East airline: {seg.airline_name} ({seg.airline_code})"
                )

    return FilterResult(True)


def validate_stopover_rules(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """
    Verifies stopover rules:
    - Stopover hub must NOT be in FORBIDDEN_STOPOVER_AIRPORTS (BKK, DMK are strictly forbidden for 3-4 days).
    - Stopover hub must be in ALLOWED_STOPOVER_HUBS.
    - Stopover duration must be between 3 and 4 days.
    """
    active_cfg = cfg or config
    hub = itinerary.stopover_hub.upper()
    if hub in FORBIDDEN_STOPOVER_AIRPORTS:
        return FilterResult(
            False,
            f"Stopover hub '{hub}' is strictly forbidden for multi-day stopovers (only transit <24h permitted)"
        )

    if hub not in active_cfg.allowed_stopover_hubs:
        return FilterResult(
            False,
            f"Stopover hub '{hub}' is not in allowed stopover hubs: {active_cfg.allowed_stopover_hubs}"
        )

    if not (active_cfg.min_stopover_days <= itinerary.stopover_days <= active_cfg.max_stopover_days):
        return FilterResult(
            False,
            f"Stopover duration {itinerary.stopover_days} days outside required {active_cfg.min_stopover_days}-{active_cfg.max_stopover_days} days"
        )

    return FilterResult(True)


def validate_vietnam_open_jaw(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """
    Verifies Vietnam open-jaw routing:
    - Must be HAN -> SGN OR SGN -> HAN.
    - Vietnam stay duration must be between 12 and 14 days.
    """
    active_cfg = cfg or config
    entry = itinerary.vietnam_entry.upper()
    exit_apt = itinerary.vietnam_exit.upper()

    valid_pairs = [("HAN", "SGN"), ("SGN", "HAN")]
    if (entry, exit_apt) not in valid_pairs:
        return FilterResult(
            False,
            f"Invalid Vietnam routing ({entry} -> {exit_apt}). Must be open-jaw (HAN->SGN or SGN->HAN)"
        )

    if not (active_cfg.min_vietnam_days <= itinerary.vietnam_days <= active_cfg.max_vietnam_days):
        return FilterResult(
            False,
            f"Vietnam stay duration {itinerary.vietnam_days} days outside required {active_cfg.min_vietnam_days}-{active_cfg.max_vietnam_days} days"
        )

    return FilterResult(True)


def validate_dates_and_airports(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """
    Verifies outbound dates, European arrival dates, and origin/return airports.
    """
    active_cfg = cfg or config
    try:
        outbound_dt = date.fromisoformat(itinerary.outbound_date)
        arrival_dt = date.fromisoformat(itinerary.return_arrival_date)
    except ValueError as e:
        return FilterResult(False, f"Invalid date format: {e}")

    # Outbound in August 2027
    if not (active_cfg.outbound_start_date <= outbound_dt <= active_cfg.outbound_end_date):
        return FilterResult(
            False,
            f"Outbound date {outbound_dt} outside allowed August window ({active_cfg.outbound_start_date} to {active_cfg.outbound_end_date})"
        )

    # Return arrival in Europe <= latest deadline (e.g. 2027-08-29)
    if arrival_dt > active_cfg.latest_return_arrival_date:
        return FilterResult(
            False,
            f"Return arrival date {arrival_dt} is after latest deadline ({active_cfg.latest_return_arrival_date})"
        )

    # Origin & Return airport validation
    if itinerary.origin.upper() not in active_cfg.origin_airports:
        return FilterResult(
            False,
            f"Origin airport '{itinerary.origin}' not in allowed list: {active_cfg.origin_airports}"
        )
    if itinerary.return_airport.upper() not in active_cfg.origin_airports:
        return FilterResult(
            False,
            f"Return airport '{itinerary.return_airport}' not in allowed list: {active_cfg.origin_airports}"
        )

    return FilterResult(True)


def validate_price_limit(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """Verifies total price limit <= MAX_PRICE_EUR (800 EUR)."""
    active_cfg = cfg or config
    if itinerary.total_price > active_cfg.max_price_eur:
        return FilterResult(
            False,
            f"Total price {itinerary.total_price:.2f} EUR exceeds maximum budget limit of {active_cfg.max_price_eur:.2f} EUR"
        )
    return FilterResult(True)


def validate_all_filters(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """Runs all strict validation checks in sequence."""
    active_cfg = cfg or config
    checks = [
        lambda it: validate_middle_east_exclusion(it),
        lambda it: validate_stopover_rules(it, active_cfg),
        lambda it: validate_vietnam_open_jaw(it, active_cfg),
        lambda it: validate_dates_and_airports(it, active_cfg),
        lambda it: validate_price_limit(it, active_cfg),
    ]
    for check in checks:
        result = check(itinerary)
        if not result.passed:
            return result
    return FilterResult(True, "All validation rules satisfied")
