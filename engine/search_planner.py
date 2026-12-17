"""
Search Planner for Multi-City Vietnam & Asian Stopover trips.
Generates all valid flight date and route slice combinations according to hard requirements.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import List, Tuple, Generator

from config import config, SearchConfig


@dataclass
class SearchPlanItem:
    pattern: str  # 'STOPOVER_OUTBOUND' or 'STOPOVER_INBOUND'
    origin: str
    return_airport: str
    stopover_hub: str
    vietnam_entry: str
    vietnam_exit: str
    outbound_date: str          # Leg 1 departure date (Europe)
    leg2_date: str              # Leg 2 departure date
    leg3_date: str              # Leg 3 departure date
    vietnam_days: int
    stopover_days: int


class SearchPlanner:
    def __init__(self, cfg: SearchConfig = config):
        self.cfg = cfg

    def generate_plan(self) -> List[SearchPlanItem]:
        """
        Generates candidate search parameter sets that satisfy:
        - Outbound in August 2027
        - Vietnam stay 12-14 days
        - Stopover stay 3-4 days
        - Return arrival <= 2027-08-29
        - Open-jaw Vietnam (HAN->SGN or SGN->HAN)
        """
        plan: List[SearchPlanItem] = []

        vietnam_directions = [
            ("HAN", "SGN"),
            ("SGN", "HAN"),
        ]

        # Stride through August 2027
        current_date = self.cfg.outbound_start_date
        step = max(1, self.cfg.departure_step_days)

        while current_date <= self.cfg.outbound_end_date:
            outbound_str = current_date.isoformat()

            # Iterate over origins
            for origin in self.cfg.origin_airports:
                # Return airport can be same or another South Germany airport
                # We test same origin, plus alternate high-volume hubs (MUC, FRA, STR)
                return_candidates = [origin]
                for alt in self.cfg.origin_airports:
                    if alt != origin and alt not in return_candidates:
                        # Add top alternatives
                        return_candidates.append(alt)

                for stopover_hub in self.cfg.allowed_stopover_hubs:
                    for vn_entry, vn_exit in vietnam_directions:
                        for vn_days in range(self.cfg.min_vietnam_days, self.cfg.max_vietnam_days + 1):
                            for stopover_days in range(self.cfg.min_stopover_days, self.cfg.max_stopover_days + 1):

                                # ----------------------------------------------
                                # Pattern 1: STOPOVER_OUTBOUND (Europe -> Hub -> VN -> Europe)
                                # ----------------------------------------------
                                # Leg 1 departs Europe on Day 0, lands Hub on Day 1
                                # Stopover stay: stopover_days in Hub
                                # Leg 2 departs Hub on Day 1 + stopover_days, lands Vietnam
                                # Vietnam stay: vn_days in Vietnam
                                # Leg 3 departs Vietnam on Day 1 + stopover_days + vn_days
                                # Lands Europe on Day 2 + stopover_days + vn_days
                                leg1_dep = current_date
                                hub_arr = leg1_dep + timedelta(days=1)
                                leg2_dep = hub_arr + timedelta(days=stopover_days)
                                vn_arr = leg2_dep  # Intra-Asia arrives same day or next
                                leg3_dep = vn_arr + timedelta(days=vn_days)
                                return_arr = leg3_dep + timedelta(days=1)

                                if return_arr <= self.cfg.latest_return_arrival_date:
                                    for ret_apt in return_candidates[:2]:  # Keep top return options
                                        plan.append(
                                            SearchPlanItem(
                                                pattern="STOPOVER_OUTBOUND",
                                                origin=origin,
                                                return_airport=ret_apt,
                                                stopover_hub=stopover_hub,
                                                vietnam_entry=vn_entry,
                                                vietnam_exit=vn_exit,
                                                outbound_date=leg1_dep.isoformat(),
                                                leg2_date=leg2_dep.isoformat(),
                                                leg3_date=leg3_dep.isoformat(),
                                                vietnam_days=vn_days,
                                                stopover_days=stopover_days,
                                            )
                                        )

                                # ----------------------------------------------
                                # Pattern 2: STOPOVER_INBOUND (Europe -> VN -> Hub -> Europe)
                                # ----------------------------------------------
                                # Leg 1 departs Europe on Day 0, lands Vietnam on Day 1
                                # Vietnam stay: vn_days in Vietnam
                                # Leg 2 departs Vietnam on Day 1 + vn_days, lands Hub
                                # Stopover stay: stopover_days in Hub
                                # Leg 3 departs Hub on Day 1 + vn_days + stopover_days
                                # Lands Europe on Day 2 + vn_days + stopover_days
                                leg1_dep_in = current_date
                                vn_arr_in = leg1_dep_in + timedelta(days=1)
                                leg2_dep_in = vn_arr_in + timedelta(days=vn_days)
                                hub_arr_in = leg2_dep_in
                                leg3_dep_in = hub_arr_in + timedelta(days=stopover_days)
                                return_arr_in = leg3_dep_in + timedelta(days=1)

                                if return_arr_in <= self.cfg.latest_return_arrival_date:
                                    for ret_apt in return_candidates[:2]:
                                        plan.append(
                                            SearchPlanItem(
                                                pattern="STOPOVER_INBOUND",
                                                origin=origin,
                                                return_airport=ret_apt,
                                                stopover_hub=stopover_hub,
                                                vietnam_entry=vn_entry,
                                                vietnam_exit=vn_exit,
                                                outbound_date=leg1_dep_in.isoformat(),
                                                leg2_date=leg2_dep_in.isoformat(),
                                                leg3_date=leg3_dep_in.isoformat(),
                                                vietnam_days=vn_days,
                                                stopover_days=stopover_days,
                                            )
                                        )

            current_date += timedelta(days=step)

        return plan
