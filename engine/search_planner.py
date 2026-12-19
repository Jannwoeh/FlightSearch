"""
Modular, airport-agnostic Search Planner for Multi-City & Open-Jaw trips.
Generates valid flight date and route slice combinations for any number and
combination of configured origin, return, destination, and stopover airports.
"""

from dataclasses import dataclass
from datetime import timedelta
import hashlib
from typing import Iterator, List, Tuple

from config import config, SearchConfig

LegSpec = Tuple[str, str, str]  # (origin_iata, destination_iata, iso_date)


@dataclass
class SearchPlanItem:
    pattern: str  # 'STOPOVER_OUTBOUND' or 'STOPOVER_INBOUND'
    origin: str
    return_airport: str
    stopover_hub: str
    vietnam_entry: str
    vietnam_exit: str
    outbound_date: str  # Leg 1 departure date
    leg2_date: str      # Leg 2 departure date
    leg3_date: str      # Leg 3 departure date
    vietnam_days: int
    stopover_days: int

    def leg_specs(self) -> Tuple[LegSpec, LegSpec, LegSpec]:
        """Return (leg1, leg2, leg3) as (origin, destination, date) tuples."""
        if self.pattern == "STOPOVER_OUTBOUND":
            return (
                (self.origin, self.stopover_hub, self.outbound_date),
                (self.stopover_hub, self.vietnam_entry, self.leg2_date),
                (self.vietnam_exit, self.return_airport, self.leg3_date),
            )
        return (
            (self.origin, self.vietnam_entry, self.outbound_date),
            (self.vietnam_exit, self.stopover_hub, self.leg2_date),
            (self.stopover_hub, self.return_airport, self.leg3_date),
        )

    @property
    def combo_hash(self) -> str:
        """Deterministic compact hash for persisting route combinations in SQLite."""
        key = (
            f"{self.pattern}|{self.origin}|{self.return_airport}|{self.stopover_hub}|"
            f"{self.vietnam_entry}|{self.vietnam_exit}|{self.outbound_date}|"
            f"{self.leg2_date}|{self.leg3_date}|{self.vietnam_days}|{self.stopover_days}"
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
        """
        origins = [a.strip().upper() for a in self.cfg.origin_airports if a.strip()]
        destination_pairs = self.cfg.destination_pairs
        stopover_hubs = self.cfg.effective_stopover_hubs

        if not origins or not destination_pairs or not stopover_hubs:
            return

        current_date = self.cfg.outbound_start_date
        step = max(1, self.cfg.departure_step_days)

        while current_date <= self.cfg.outbound_end_date:
            for origin in origins:
                return_candidates = self._return_candidates_for_origin(origin)
                if not return_candidates:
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
                                return_arr = leg3_dep + timedelta(days=1)

                                if return_arr <= self.cfg.latest_return_arrival_date:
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
                                return_arr_in = leg3_dep_in + timedelta(days=1)

                                if return_arr_in <= self.cfg.latest_return_arrival_date:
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

            current_date += timedelta(days=step)

    def generate_plan(self) -> List[SearchPlanItem]:
        """Materialize all planned search items as a list (backward-compatible wrapper)."""
        return list(self.iter_plan())
