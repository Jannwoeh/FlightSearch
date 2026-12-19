"""
Modular, airport-agnostic Search Planner for Multi-City & Open-Jaw trips.
Generates valid 2-leg, 3-leg, and 4-leg flight date and route slice combinations
for any number and combination of configured origin, return, destination, and
stopover airports via a memory-efficient lazy streaming generator.
"""

from dataclasses import dataclass
from datetime import timedelta
import hashlib
from typing import Iterator, List, Optional, Tuple

from config import config, SearchConfig

LegSpec = Tuple[str, str, str]  # (origin_iata, destination_iata, iso_date)
RoundTripSpec = Tuple[str, str, str, str]  # (origin_iata, dest_iata, outbound_date, return_date)


@dataclass
class SearchPlanItem:
    pattern: str  # 'NO_STOPOVER', 'STOPOVER_OUTBOUND', 'STOPOVER_INBOUND', 'HUB_ROUNDTRIP', 'DOUBLE_STOPOVER'
    origin: str
    return_airport: str
    stopover_hub: str
    vietnam_entry: str
    vietnam_exit: str
    outbound_date: str  # Leg 1 departure date
    leg2_date: str      # Leg 2 departure date
    leg3_date: str      # Leg 3 departure date (empty for 2-leg NO_STOPOVER)
    vietnam_days: int
    stopover_days: int
    second_stopover_hub: str = ""
    second_stopover_days: int = 0
    leg4_date: str = ""  # Leg 4 departure date (for 4-leg HUB_ROUNDTRIP / DOUBLE_STOPOVER)

    def leg_specs(self) -> Tuple[LegSpec, ...]:
        """Return ordered (origin, destination, date) tuples for all legs in this plan item."""
        if self.pattern == "NO_STOPOVER":
            return (
                (self.origin, self.vietnam_entry, self.outbound_date),
                (self.vietnam_exit, self.return_airport, self.leg2_date),
            )
        if self.pattern == "STOPOVER_OUTBOUND":
            return (
                (self.origin, self.stopover_hub, self.outbound_date),
                (self.stopover_hub, self.vietnam_entry, self.leg2_date),
                (self.vietnam_exit, self.return_airport, self.leg3_date),
            )
        if self.pattern == "STOPOVER_INBOUND":
            return (
                (self.origin, self.vietnam_entry, self.outbound_date),
                (self.vietnam_exit, self.stopover_hub, self.leg2_date),
                (self.stopover_hub, self.return_airport, self.leg3_date),
            )
        # 4-leg patterns: HUB_ROUNDTRIP & DOUBLE_STOPOVER
        hub2 = self.second_stopover_hub or self.stopover_hub
        return (
            (self.origin, self.stopover_hub, self.outbound_date),
            (self.stopover_hub, self.vietnam_entry, self.leg2_date),
            (self.vietnam_exit, hub2, self.leg3_date),
            (hub2, self.return_airport, self.leg4_date),
        )

    @property
    def leg_count(self) -> int:
        return len(self.leg_specs())

    def outer_leg_specs(self) -> Tuple[LegSpec, LegSpec]:
        """Return the first and last (long-haul) legs used for Stage-1 prefetching and early pruning."""
        specs = self.leg_specs()
        return specs[0], specs[-1]

    def inner_leg_specs(self) -> Tuple[LegSpec, ...]:
        """Return intermediate connector legs (0 for 2-leg, 1 for 3-leg, 2 for 4-leg)."""
        specs = self.leg_specs()
        return specs[1:-1]

    def roundtrip_outer_spec(self) -> Optional[RoundTripSpec]:
        """
        Return a (origin, remote_hub, outbound_date, return_date) round-trip spec
        when the first and last legs form a symmetric round-trip (origin == return_airport
        and first_leg.destination == last_leg.origin).
        """
        first_leg, last_leg = self.outer_leg_specs()
        if first_leg[0] == last_leg[1] and first_leg[1] == last_leg[0]:
            return (first_leg[0], first_leg[1], first_leg[2], last_leg[2])
        return None

    @property
    def combo_hash(self) -> str:
        """Deterministic compact hash for persisting route combinations in SQLite."""
        key = (
            f"{self.pattern}|{self.origin}|{self.return_airport}|{self.stopover_hub}|"
            f"{self.second_stopover_hub}|{self.vietnam_entry}|{self.vietnam_exit}|"
            f"{self.outbound_date}|{self.leg2_date}|{self.leg3_date}|{self.leg4_date}|"
            f"{self.vietnam_days}|{self.stopover_days}|{self.second_stopover_days}"
        )
        return hashlib.blake2b(key.encode("utf-8"), digest_size=16).hexdigest()


class SearchPlanner:
    def __init__(self, cfg: SearchConfig = config):
        self.cfg = cfg

    def _return_candidates_for_origin(self, origin: str) -> List[str]:
        """Build ordered return airport candidates for a given origin airport."""
        effective_returns = [a.strip().upper() for a in self.cfg.effective_return_airports if a.strip()]
        candidates: List[str] = []
        if origin in effective_returns:
            candidates.append(origin)
        for apt in effective_returns:
            if apt not in candidates:
                candidates.append(apt)

        cap = self.cfg.max_return_airports_per_origin
        if cap > 0:
            return candidates[:cap]
        return candidates

    def iter_plan(self) -> Iterator[SearchPlanItem]:
        """
        Lazily yield candidate search parameter sets from SearchConfig.
        Memory-efficient streaming generator for large combinatorial airport spaces.
        Note: Westbound return flights from Asia to Europe can arrive on the same calendar day
        (+0 days due to timezones), so the planner checks last_leg_dep <= latest_return_arrival_date
        and delegates exact arrival-date validation to SearchEngine using real flight schedules.
        """
        origins = [a.strip().upper() for a in self.cfg.origin_airports if a.strip()]
        destination_pairs = self.cfg.destination_pairs
        stopover_hubs = self.cfg.effective_stopover_hubs

        if not origins or not destination_pairs:
            return

        current_date = self.cfg.outbound_start_date
        step = max(1, self.cfg.departure_step_days)
        deadline = self.cfg.latest_return_arrival_date

        while current_date <= self.cfg.outbound_end_date:
            for origin in origins:
                return_candidates = self._return_candidates_for_origin(origin)
                if not return_candidates:
                    continue

                # Pattern 0: NO_STOPOVER (2-leg direct / open-jaw benchmark)
                if self.cfg.include_no_stopover:
                    for dest_entry, dest_exit in destination_pairs:
                        if origin in (dest_entry, dest_exit):
                            continue
                        for stay_days in range(self.cfg.min_vietnam_days, self.cfg.max_vietnam_days + 1):
                            leg1_dep = current_date
                            dest_arr = leg1_dep + timedelta(days=1)
                            leg2_dep = dest_arr + timedelta(days=stay_days)
                            if leg2_dep <= deadline:
                                for ret_apt in return_candidates:
                                    if ret_apt in (dest_entry, dest_exit):
                                        continue
                                    yield SearchPlanItem(
                                        pattern="NO_STOPOVER",
                                        origin=origin,
                                        return_airport=ret_apt,
                                        stopover_hub="",
                                        vietnam_entry=dest_entry,
                                        vietnam_exit=dest_exit,
                                        outbound_date=leg1_dep.isoformat(),
                                        leg2_date=leg2_dep.isoformat(),
                                        leg3_date="",
                                        vietnam_days=stay_days,
                                        stopover_days=0,
                                    )

                if not stopover_hubs:
                    continue

                for stopover_hub in stopover_hubs:
                    if stopover_hub == origin:
                        continue

                    for dest_entry, dest_exit in destination_pairs:
                        if stopover_hub in (dest_entry, dest_exit):
                            continue

                        for stay_days in range(self.cfg.min_vietnam_days, self.cfg.max_vietnam_days + 1):
                            for stopover_days in range(self.cfg.min_stopover_days, self.cfg.max_stopover_days + 1):
                                # Pattern 1: STOPOVER_OUTBOUND (Origin -> Hub -> Dest -> Return)
                                leg1_dep = current_date
                                hub_arr = leg1_dep + timedelta(days=1)
                                leg2_dep = hub_arr + timedelta(days=stopover_days)
                                leg3_dep = leg2_dep + timedelta(days=stay_days)

                                if leg3_dep <= deadline:
                                    for ret_apt in return_candidates:
                                        if ret_apt == stopover_hub:
                                            continue
                                        yield SearchPlanItem(
                                            pattern="STOPOVER_OUTBOUND",
                                            origin=origin,
                                            return_airport=ret_apt,
                                            stopover_hub=stopover_hub,
                                            vietnam_entry=dest_entry,
                                            vietnam_exit=dest_exit,
                                            outbound_date=leg1_dep.isoformat(),
                                            leg2_date=leg2_dep.isoformat(),
                                            leg3_date=leg3_dep.isoformat(),
                                            vietnam_days=stay_days,
                                            stopover_days=stopover_days,
                                        )

                                # Pattern 2: STOPOVER_INBOUND (Origin -> Dest -> Hub -> Return)
                                leg1_dep_in = current_date
                                dest_arr_in = leg1_dep_in + timedelta(days=1)
                                leg2_dep_in = dest_arr_in + timedelta(days=stay_days)
                                leg3_dep_in = leg2_dep_in + timedelta(days=stopover_days)

                                if leg3_dep_in <= deadline:
                                    for ret_apt in return_candidates:
                                        if ret_apt == stopover_hub:
                                            continue
                                        yield SearchPlanItem(
                                            pattern="STOPOVER_INBOUND",
                                            origin=origin,
                                            return_airport=ret_apt,
                                            stopover_hub=stopover_hub,
                                            vietnam_entry=dest_entry,
                                            vietnam_exit=dest_exit,
                                            outbound_date=leg1_dep_in.isoformat(),
                                            leg2_date=leg2_dep_in.isoformat(),
                                            leg3_date=leg3_dep_in.isoformat(),
                                            vietnam_days=stay_days,
                                            stopover_days=stopover_days,
                                        )

                                # Pattern 3a: HUB_ROUNDTRIP outbound stopover (Origin -> Hub [stopover] -> Entry, Exit -> Hub [transfer] -> Return)
                                # Pattern 3b: HUB_ROUNDTRIP inbound stopover (Origin -> Hub [transfer] -> Entry, Exit -> Hub [stopover] -> Return)
                                if self.cfg.include_hub_roundtrip:
                                    leg4_dep_rt_out = leg3_dep + timedelta(days=1)
                                    if leg4_dep_rt_out <= deadline:
                                        for ret_apt in return_candidates:
                                            if ret_apt == stopover_hub:
                                                continue
                                            yield SearchPlanItem(
                                                pattern="HUB_ROUNDTRIP",
                                                origin=origin,
                                                return_airport=ret_apt,
                                                stopover_hub=stopover_hub,
                                                second_stopover_hub=stopover_hub,
                                                vietnam_entry=dest_entry,
                                                vietnam_exit=dest_exit,
                                                outbound_date=leg1_dep.isoformat(),
                                                leg2_date=leg2_dep.isoformat(),
                                                leg3_date=leg3_dep.isoformat(),
                                                leg4_date=leg4_dep_rt_out.isoformat(),
                                                vietnam_days=stay_days,
                                                stopover_days=stopover_days,
                                                second_stopover_days=0,
                                            )

                                    # Inbound stopover variant via same hub (1-day transfer outbound, multi-day stopover inbound)
                                    leg2_dep_rt_in = hub_arr + timedelta(days=1)
                                    leg3_dep_rt_in = leg2_dep_rt_in + timedelta(days=stay_days)
                                    leg4_dep_rt_in = leg3_dep_rt_in + timedelta(days=stopover_days)
                                    if leg4_dep_rt_in <= deadline:
                                        for ret_apt in return_candidates:
                                            if ret_apt == stopover_hub:
                                                continue
                                            yield SearchPlanItem(
                                                pattern="HUB_ROUNDTRIP",
                                                origin=origin,
                                                return_airport=ret_apt,
                                                stopover_hub=stopover_hub,
                                                second_stopover_hub=stopover_hub,
                                                vietnam_entry=dest_entry,
                                                vietnam_exit=dest_exit,
                                                outbound_date=leg1_dep.isoformat(),
                                                leg2_date=leg2_dep_rt_in.isoformat(),
                                                leg3_date=leg3_dep_rt_in.isoformat(),
                                                leg4_date=leg4_dep_rt_in.isoformat(),
                                                vietnam_days=stay_days,
                                                stopover_days=stopover_days,
                                                second_stopover_days=0,
                                            )

                                # Pattern 4: DOUBLE_STOPOVER (4-leg with multi-day stopover on both directions)
                                if self.cfg.include_double_stopover:
                                    for second_hub in stopover_hubs:
                                        if second_hub in (dest_entry, dest_exit):
                                            continue
                                        for second_days in range(
                                            self.cfg.min_stopover_days, self.cfg.max_stopover_days + 1
                                        ):
                                            leg4_dep_dbl = leg3_dep + timedelta(days=second_days)
                                            if leg4_dep_dbl <= deadline:
                                                for ret_apt in return_candidates:
                                                    if ret_apt == second_hub:
                                                        continue
                                                    yield SearchPlanItem(
                                                        pattern="DOUBLE_STOPOVER",
                                                        origin=origin,
                                                        return_airport=ret_apt,
                                                        stopover_hub=stopover_hub,
                                                        second_stopover_hub=second_hub,
                                                        vietnam_entry=dest_entry,
                                                        vietnam_exit=dest_exit,
                                                        outbound_date=leg1_dep.isoformat(),
                                                        leg2_date=leg2_dep.isoformat(),
                                                        leg3_date=leg3_dep.isoformat(),
                                                        leg4_date=leg4_dep_dbl.isoformat(),
                                                        vietnam_days=stay_days,
                                                        stopover_days=stopover_days,
                                                        second_stopover_days=second_days,
                                                    )

            current_date += timedelta(days=step)

    def generate_plan(self) -> List[SearchPlanItem]:
        """Materialize all planned search items as a list (backward-compatible wrapper)."""
        return list(self.iter_plan())
