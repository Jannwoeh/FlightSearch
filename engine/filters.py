"""
Modular, config-driven filters and validators for the FlightSearch pipeline.
Enforces transit/airline exclusions, stopover rules, destination routing,
duration limits, date boundaries, and budget caps independent of specific airports.
"""

from datetime import date
import logging
from typing import Callable, Optional, Sequence, Set

from config import (
    MIDDLE_EAST_AIRPORTS,
    MIDDLE_EAST_AIRLINE_CODES,
    MIDDLE_EAST_AIRLINE_NAMES,
    config,
    SearchConfig,
)
from database.models import Itinerary

logger = logging.getLogger(__name__)


class FilterResult:
    def __init__(self, passed: bool, reason: str = ""):
        self.passed = passed
        self.reason = reason

    def __bool__(self) -> bool:
        return self.passed

    def __repr__(self) -> str:
        return f"<FilterResult passed={self.passed} reason='{self.reason}'>"


FilterFn = Callable[[Itinerary, SearchConfig], FilterResult]


def is_middle_east_airport(
    airport_code: str,
    excluded_airports: Optional[Set[str]] = None,
) -> bool:
    """Check if an airport code belongs to the excluded transit blocklist."""
    if not airport_code:
        return False
    blocklist = excluded_airports if excluded_airports is not None else MIDDLE_EAST_AIRPORTS
    return airport_code.strip().upper() in blocklist


def is_middle_east_airline(
    airline_code: str,
    airline_name: str = "",
    excluded_codes: Optional[Set[str]] = None,
    excluded_names: Optional[Sequence[str]] = None,
) -> bool:
    """Check if an airline code or name belongs to excluded carriers."""
    codes = excluded_codes if excluded_codes is not None else MIDDLE_EAST_AIRLINE_CODES
    names = excluded_names if excluded_names is not None else MIDDLE_EAST_AIRLINE_NAMES
    if airline_code and airline_code.strip().upper() in codes:
        return True
    if airline_name:
        name_lower = airline_name.strip().lower()
        for forbidden in names:
            if forbidden in name_lower:
                return True
    return False


def validate_middle_east_exclusion(
    itinerary: Itinerary,
    cfg: Optional[SearchConfig] = None,
) -> FilterResult:
    """
    STRICT transit & airline exclusion check:
    Ensures that NO flight segment touches an excluded transit airport or airline.
    """
    active_cfg = cfg or config
    excluded_apts = active_cfg.excluded_transit_airports
    excluded_codes = active_cfg.excluded_airline_codes
    excluded_names = active_cfg.excluded_airline_names

    for leg_idx, leg in enumerate(itinerary.legs, start=1):
        if is_middle_east_airport(leg.origin, excluded_apts):
            return FilterResult(False, f"Leg {leg_idx} origin '{leg.origin}' is in the Middle East")
        if is_middle_east_airport(leg.destination, excluded_apts):
            return FilterResult(False, f"Leg {leg_idx} destination '{leg.destination}' is in the Middle East")

        for stop in leg.layover_airports:
            if is_middle_east_airport(stop, excluded_apts):
                return FilterResult(False, f"Leg {leg_idx} layover '{stop}' is in the Middle East")

        for seg_idx, seg in enumerate(leg.segments, start=1):
            if is_middle_east_airport(seg.departure_airport, excluded_apts):
                return FilterResult(
                    False,
                    f"Leg {leg_idx} Segment {seg_idx} departure airport '{seg.departure_airport}' is in the Middle East",
                )
            if is_middle_east_airport(seg.arrival_airport, excluded_apts):
                return FilterResult(
                    False,
                    f"Leg {leg_idx} Segment {seg_idx} arrival airport '{seg.arrival_airport}' is in the Middle East",
                )
            for stop in seg.layover_airports:
                if is_middle_east_airport(stop, excluded_apts):
                    return FilterResult(
                        False,
                        f"Leg {leg_idx} Segment {seg_idx} intermediate stop '{stop}' is in the Middle East",
                    )

            if is_middle_east_airline(seg.airline_code, seg.airline_name, excluded_codes, excluded_names):
                return FilterResult(
                    False,
                    f"Leg {leg_idx} Segment {seg_idx} operates with forbidden Middle East airline: {seg.airline_name} ({seg.airline_code})",
                )

    return FilterResult(True)


def validate_stopover_rules(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """
    Verifies stopover rules dynamically from SearchConfig:
    - NO_STOPOVER allows empty stopover_hub and stopover_days == 0.
    - Stopover hubs must NOT be in cfg.forbidden_stopover_airports.
    - Stopover hubs must be in cfg.effective_stopover_hubs.
    - Stopover durations must be within [min_stopover_days, max_stopover_days].
    """
    active_cfg = cfg or config

    if itinerary.pattern == "NO_STOPOVER":
        if itinerary.stopover_hub or itinerary.stopover_days != 0:
            return FilterResult(
                False,
                "NO_STOPOVER itinerary must not declare a multi-day stopover hub or duration",
            )
        return FilterResult(True)

    hub = itinerary.stopover_hub.upper()
    if hub in active_cfg.forbidden_stopover_airports:
        return FilterResult(
            False,
            f"Stopover hub '{hub}' is strictly forbidden for multi-day stopovers (only transit <24h permitted)",
        )

    allowed_hubs = {h.upper() for h in active_cfg.effective_stopover_hubs}
    if hub not in allowed_hubs:
        return FilterResult(
            False,
            f"Stopover hub '{hub}' is not in allowed stopover hubs: {active_cfg.effective_stopover_hubs}",
        )

    if not (active_cfg.min_stopover_days <= itinerary.stopover_days <= active_cfg.max_stopover_days):
        return FilterResult(
            False,
            f"Stopover duration {itinerary.stopover_days} days outside required "
            f"{active_cfg.min_stopover_days}-{active_cfg.max_stopover_days} days",
        )

    second_hub = (itinerary.second_stopover_hub or "").upper()
    if second_hub:
        if second_hub in active_cfg.forbidden_stopover_airports:
            return FilterResult(
                False,
                f"Second stopover hub '{second_hub}' is strictly forbidden for multi-day stopovers",
            )
        if second_hub not in allowed_hubs:
            return FilterResult(
                False,
                f"Second stopover hub '{second_hub}' is not in allowed stopover hubs: {active_cfg.effective_stopover_hubs}",
            )

    if itinerary.second_stopover_days > 0 and not (
        active_cfg.min_stopover_days <= itinerary.second_stopover_days <= active_cfg.max_stopover_days
    ):
        return FilterResult(
            False,
            f"Second stopover duration {itinerary.second_stopover_days} days outside required "
            f"{active_cfg.min_stopover_days}-{active_cfg.max_stopover_days} days",
        )

    return FilterResult(True)


def validate_destination_routing(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """
    Verifies destination entry/exit routing and stay duration dynamically from SearchConfig.
    Works for any number of configured destination airports (1 = round-trip, >=2 = open-jaw or any pair).
    """
    active_cfg = cfg or config
    entry = itinerary.vietnam_entry.upper()
    exit_apt = itinerary.vietnam_exit.upper()

    valid_pairs = active_cfg.destination_pairs
    if (entry, exit_apt) not in valid_pairs:
        return FilterResult(
            False,
            f"Invalid destination routing ({entry} -> {exit_apt}). Allowed pairs: {valid_pairs}",
        )

    if not (active_cfg.min_vietnam_days <= itinerary.vietnam_days <= active_cfg.max_vietnam_days):
        return FilterResult(
            False,
            f"Destination stay duration {itinerary.vietnam_days} days outside required "
            f"{active_cfg.min_vietnam_days}-{active_cfg.max_vietnam_days} days",
        )

    return FilterResult(True)


# Backward-compatible alias
validate_vietnam_open_jaw = validate_destination_routing


def validate_dates_and_airports(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """
    Verifies outbound dates, return arrival dates, and origin/return airports.
    """
    active_cfg = cfg or config
    try:
        outbound_dt = date.fromisoformat(itinerary.outbound_date)
        arrival_dt = date.fromisoformat(itinerary.return_arrival_date)
    except ValueError as e:
        return FilterResult(False, f"Invalid date format: {e}")

    if not (active_cfg.outbound_start_date <= outbound_dt <= active_cfg.outbound_end_date):
        return FilterResult(
            False,
            f"Outbound date {outbound_dt} outside allowed window "
            f"({active_cfg.outbound_start_date} to {active_cfg.outbound_end_date})",
        )

    if arrival_dt > active_cfg.latest_return_arrival_date:
        return FilterResult(
            False,
            f"Return arrival date {arrival_dt} is after latest deadline ({active_cfg.latest_return_arrival_date})",
        )

    allowed_origins = {a.upper() for a in active_cfg.origin_airports}
    allowed_returns = {a.upper() for a in active_cfg.effective_return_airports}

    if itinerary.origin.upper() not in allowed_origins:
        return FilterResult(
            False,
            f"Origin airport '{itinerary.origin}' not in allowed list: {active_cfg.origin_airports}",
        )
    if itinerary.return_airport.upper() not in allowed_returns:
        return FilterResult(
            False,
            f"Return airport '{itinerary.return_airport}' not in allowed list: {active_cfg.effective_return_airports}",
        )

    return FilterResult(True)


def validate_price_limit(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """Verifies total price limit <= cfg.max_price_eur."""
    active_cfg = cfg or config
    if itinerary.total_price > active_cfg.max_price_eur:
        return FilterResult(
            False,
            f"Total price {itinerary.total_price:.2f} EUR exceeds maximum budget limit of {active_cfg.max_price_eur:.2f} EUR",
        )
    return FilterResult(True)


def validate_leg_chronology(itinerary: Itinerary, cfg: Optional[SearchConfig] = None) -> FilterResult:
    """
    Verifies chronological consistency across all legs of an itinerary:
    each leg must arrive on or before the next leg departs (and not overlap in time on same-day transfers).
    """
    legs = itinerary.legs
    if len(legs) < 2:
        return FilterResult(True)

    for idx in range(len(legs) - 1):
        prev_leg = legs[idx]
        next_leg = legs[idx + 1]
        try:
            prev_arr = date.fromisoformat(prev_leg.arrival_date)
            next_dep = date.fromisoformat(next_leg.departure_date)
        except ValueError as e:
            return FilterResult(False, f"Invalid leg date format between leg {idx + 1} and {idx + 2}: {e}")

        if prev_arr > next_dep:
            return FilterResult(
                False,
                f"Leg {idx + 1} arrives on {prev_arr} after Leg {idx + 2} departs on {next_dep}",
            )
        if (
            prev_arr == next_dep
            and "T" in prev_leg.arrival_time
            and "T" in next_leg.departure_time
            and prev_leg.arrival_time > next_leg.departure_time
        ):
            return FilterResult(
                False,
                f"Leg {idx + 1} arrives at {prev_leg.arrival_time} after Leg {idx + 2} departs at {next_leg.departure_time}",
            )

    return FilterResult(True)


DEFAULT_FILTER_PIPELINE: Sequence[FilterFn] = (
    validate_middle_east_exclusion,
    validate_stopover_rules,
    validate_destination_routing,
    validate_dates_and_airports,
    validate_leg_chronology,
    validate_price_limit,
)


def validate_all_filters(
    itinerary: Itinerary,
    cfg: Optional[SearchConfig] = None,
    filters: Optional[Sequence[FilterFn]] = None,
) -> FilterResult:
    """Runs a modular sequence of validation checks against the itinerary."""
    active_cfg = cfg or config
    pipeline = filters if filters is not None else DEFAULT_FILTER_PIPELINE
    for check in pipeline:
        result = check(itinerary, active_cfg)
        if not result.passed:
            return result
    return FilterResult(True, "All validation rules satisfied")
