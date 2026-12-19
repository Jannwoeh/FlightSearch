"""
Modular Flight Search Engine with Two-Stage Parallel Prefetching and SQLite Caching.
Scales efficiently regardless of the number or choice of configured airports by:
1. Prefetching unique outer legs (Leg 1 & Leg 3) in parallel.
2. Pruning combinations that already exceed the budget before querying Leg 2.
3. Prefetching only the surviving unique connector legs (Leg 2).
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import logging
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from config import config, SearchConfig
from database.db import Database
from database.models import Itinerary, FlightLeg, FlightSegment
from engine.deep_links import generate_deep_links
from engine.filters import (
    DEFAULT_FILTER_PIPELINE,
    FilterFn,
    is_middle_east_airline,
    is_middle_east_airport,
    validate_all_filters,
)
from engine.search_planner import LegSpec, SearchPlanItem, SearchPlanner
from providers.base import FlightProvider
from providers.factory import get_flight_provider

logger = logging.getLogger(__name__)


class SearchEngine:
    def __init__(
        self,
        cfg: SearchConfig = config,
        db: Optional[Database] = None,
        provider: Optional[FlightProvider] = None,
        planner: Optional[SearchPlanner] = None,
        filters: Optional[Sequence[FilterFn]] = None,
        no_cache: bool = False,
    ):
        self.cfg = cfg
        self.db = db or Database(cfg.sqlite_db_path)
        self.provider = provider or get_flight_provider(cfg)
        self.planner = planner or SearchPlanner(cfg)
        self.filters = filters if filters is not None else DEFAULT_FILTER_PIPELINE
        self.no_cache = no_cache
        self._mem_cache: Dict[str, List[FlightLeg]] = {}

    @staticmethod
    def _deserialize_legs(cached: List[dict]) -> List[FlightLeg]:
        """Reconstruct FlightLeg dataclasses from cached JSON dictionaries."""
        legs: List[FlightLeg] = []
        for item in cached:
            segs = [FlightSegment(**s) for s in item.get("segments", [])]
            legs.append(
                FlightLeg(
                    origin=item["origin"],
                    destination=item["destination"],
                    departure_date=item["departure_date"],
                    arrival_date=item["arrival_date"],
                    departure_time=item["departure_time"],
                    arrival_time=item["arrival_time"],
                    price=float(item["price"]),
                    segments=segs,
                )
            )
        return legs

    def _is_leg_allowed(self, leg: FlightLeg) -> bool:
        """Fast leg-level transit & airline exclusion check before itinerary assembly."""
        excluded_apts = self.cfg.excluded_transit_airports
        excluded_codes = self.cfg.excluded_airline_codes
        excluded_names = self.cfg.excluded_airline_names

        if is_middle_east_airport(leg.origin, excluded_apts) or is_middle_east_airport(
            leg.destination, excluded_apts
        ):
            return False
        for stop in leg.layover_airports:
            if is_middle_east_airport(stop, excluded_apts):
                return False
        for seg in leg.segments:
            if is_middle_east_airport(seg.departure_airport, excluded_apts) or is_middle_east_airport(
                seg.arrival_airport, excluded_apts
            ):
                return False
            for stop in seg.layover_airports:
                if is_middle_east_airport(stop, excluded_apts):
                    return False
            if is_middle_east_airline(seg.airline_code, seg.airline_name, excluded_codes, excluded_names):
                return False
        return True

    def _cheapest_allowed_leg(self, leg_spec: LegSpec) -> Optional[FlightLeg]:
        """Return the cheapest policy-compliant FlightLeg for a (origin, dest, date) spec."""
        legs = self._get_or_query_leg(*leg_spec)
        if not legs:
            return None
        allowed = [leg for leg in legs if self._is_leg_allowed(leg)]
        if not allowed:
            return None
        return min(allowed, key=lambda x: x.price)

    def _get_or_query_leg(self, origin: str, destination: str, travel_date: str) -> List[FlightLeg]:
        """Fetch flight leg from in-memory cache, SQLite cache, or query provider."""
        cache_key = f"leg:{origin}:{destination}:{travel_date}"

        if cache_key in self._mem_cache:
            return self._mem_cache[cache_key]

        if not self.no_cache:
            cached = self.db.get_cached_search(cache_key)
            if cached is not None:
                legs = self._deserialize_legs(cached)
                self._mem_cache[cache_key] = legs
                return legs

        try:
            results = self.provider.search_leg(origin, destination, travel_date)
            serializable = [leg.to_dict() for leg in results]
            self.db.set_cached_search(cache_key, serializable, ttl_hours=self.cfg.cache_ttl_hours)
            self._mem_cache[cache_key] = results
            return results
        except Exception as e:
            logger.error(f"Error querying leg {origin}->{destination} on {travel_date}: {e}")
            return []

    def _prefetch_legs_parallel(self, unique_legs: List[LegSpec], stage_label: str = "legs") -> None:
        """Fetch uncached legs in parallel using a ThreadPoolExecutor."""
        missing_legs: List[LegSpec] = []
        for orig, dest, dt in unique_legs:
            cache_key = f"leg:{orig}:{dest}:{dt}"
            if cache_key in self._mem_cache:
                continue
            if not self.no_cache:
                cached = self.db.get_cached_search(cache_key)
                if cached is not None:
                    self._mem_cache[cache_key] = self._deserialize_legs(cached)
                    continue
            missing_legs.append((orig, dest, dt))

        if not missing_legs:
            logger.info(f"All required {stage_label} already present in local cache.")
            return

        workers = max(1, min(self.cfg.max_parallel_workers, 12))
        total_missing = len(missing_legs)
        logger.info(
            f"Prefetching {total_missing:,} uncached {stage_label} in parallel with {workers} workers..."
        )

        def worker_fetch(orig: str, dest: str, dt: str) -> Tuple[str, str, str, List[FlightLeg]]:
            try:
                legs = self.provider.search_leg(orig, dest, dt)
                return orig, dest, dt, legs
            except Exception as e:
                logger.warning(f"Failed fetching leg {orig}->{dest} on {dt}: {e}")
                return orig, dest, dt, []

        completed_count = 0
        obs_batch: List[Tuple[Any, ...]] = []
        batch_limit = max(50, self.cfg.analytics_batch_size)
        now_iso = datetime.now().isoformat()

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(worker_fetch, o, d, dt) for o, d, dt in missing_legs]
            for future in as_completed(futures):
                orig, dest, dt, legs = future.result()
                cache_key = f"leg:{orig}:{dest}:{dt}"
                self._mem_cache[cache_key] = legs
                serializable = [leg.to_dict() for leg in legs]
                self.db.set_cached_search(cache_key, serializable, ttl_hours=self.cfg.cache_ttl_hours)

                if legs:
                    cheapest = min(legs, key=lambda x: x.price)
                    best_airline = cheapest.segments[0].airline_code if cheapest.segments else ""
                    stops = len(cheapest.layover_airports)
                    duration = sum(s.duration_minutes for s in cheapest.segments)
                    obs_batch.append((
                        orig, dest, dt, cheapest.price, len(legs),
                        best_airline, stops, duration, self.cfg.flight_provider, now_iso,
                    ))
                    if len(obs_batch) >= batch_limit:
                        self.db.record_leg_observations_batch(obs_batch, commit=False)
                        obs_batch.clear()

                completed_count += 1
                if completed_count % 150 == 0 or completed_count == total_missing:
                    pct = (completed_count / total_missing) * 100
                    logger.info(
                        f"Parallel prefetch ({stage_label}): {completed_count:,}/{total_missing:,} ({pct:.1f}%)..."
                    )

        if obs_batch:
            self.db.record_leg_observations_batch(obs_batch, commit=False)
        self.db.commit()

    def execute_search(self, max_deals: int = 50) -> Tuple[List[Itinerary], List[Itinerary]]:
        """
        Executes modular two-stage search across planned combinations.
        Returns:
            (all_deals_found, deals_to_notify)
        """
        run_id = self.db.start_run()
        logger.info(f"Starting flight search run #{run_id} using provider '{self.cfg.flight_provider}'...")

        # Stage 1: Stream plan lazily to collect only unique outer legs (O(unique_legs) memory)
        outer_legs: Set[LegSpec] = set()
        total_plan_count = 0
        for item in self.planner.iter_plan():
            total_plan_count += 1
            l1_spec, _, l3_spec = item.leg_specs()
            outer_legs.add(l1_spec)
            outer_legs.add(l3_spec)

        logger.info(
            f"Streaming {total_plan_count:,} candidate trip combinations "
            f"({len(outer_legs):,} unique outer legs)."
        )

        self._prefetch_legs_parallel(list(outer_legs), stage_label="outer legs (Leg 1 & 3)")

        # Stage 2: Streaming early price pruning before querying any Leg 2 routes
        surviving_candidates: List[Tuple[SearchPlanItem, FlightLeg, LegSpec, FlightLeg]] = []
        needed_leg2_specs: Set[LegSpec] = set()
        combo_batch: List[Tuple[Any, ...]] = []
        batch_limit = max(50, self.cfg.analytics_batch_size)
        now_iso = datetime.now().isoformat()

        def _flush_combos() -> None:
            if combo_batch:
                self.db.upsert_route_combinations_batch(combo_batch, commit=False)
                combo_batch.clear()

        for item in self.planner.iter_plan():
            l1_spec, l2_spec, l3_spec = item.leg_specs()
            best_l1 = self._cheapest_allowed_leg(l1_spec)
            best_l3 = self._cheapest_allowed_leg(l3_spec) if best_l1 else None

            if not best_l1 or not best_l3:
                combo_batch.append((
                    item.combo_hash, item.pattern, item.origin, item.return_airport,
                    item.stopover_hub, item.vietnam_entry, item.vietnam_exit,
                    item.outbound_date, item.leg2_date, item.leg3_date,
                    item.vietnam_days, item.stopover_days, "NO_OUTER_FLIGHTS", None, None, now_iso,
                ))
                if len(combo_batch) >= batch_limit:
                    _flush_combos()
                continue

            outer_sum = round(best_l1.price + best_l3.price, 2)
            # Prune if outer legs alone already exceed the total budget
            if outer_sum > self.cfg.max_price_eur:
                combo_batch.append((
                    item.combo_hash, item.pattern, item.origin, item.return_airport,
                    item.stopover_hub, item.vietnam_entry, item.vietnam_exit,
                    item.outbound_date, item.leg2_date, item.leg3_date,
                    item.vietnam_days, item.stopover_days, "PRUNED_OUTER", outer_sum, None, now_iso,
                ))
                if len(combo_batch) >= batch_limit:
                    _flush_combos()
                continue

            surviving_candidates.append((item, best_l1, l2_spec, best_l3))
            needed_leg2_specs.add(l2_spec)

        _flush_combos()
        self.db.commit()

        logger.info(
            f"Pruned {total_plan_count - len(surviving_candidates):,}/{total_plan_count:,} combinations before Leg 2; "
            f"{len(needed_leg2_specs):,} unique Leg 2 routes remaining."
        )

        # Stage 3: Prefetch only the surviving unique Leg 2 routes
        if needed_leg2_specs:
            self._prefetch_legs_parallel(list(needed_leg2_specs), stage_label="connector legs (Leg 2)")

        # Stage 4: Assemble, validate, deduplicate, and persist itineraries + combination analytics
        valid_deals: List[Itinerary] = []
        deals_to_notify: List[Itinerary] = []
        seen_signatures: Set[str] = set()

        for item, best_l1, l2_spec, best_l3 in surviving_candidates:
            outer_sum = round(best_l1.price + best_l3.price, 2)
            best_l2 = self._cheapest_allowed_leg(l2_spec)
            if not best_l2:
                combo_batch.append((
                    item.combo_hash, item.pattern, item.origin, item.return_airport,
                    item.stopover_hub, item.vietnam_entry, item.vietnam_exit,
                    item.outbound_date, item.leg2_date, item.leg3_date,
                    item.vietnam_days, item.stopover_days, "NO_LEG2_FLIGHTS", outer_sum, None, now_iso,
                ))
                if len(combo_batch) >= batch_limit:
                    _flush_combos()
                continue

            total_cost = round(best_l1.price + best_l2.price + best_l3.price, 2)
            if total_cost > self.cfg.max_price_eur:
                combo_batch.append((
                    item.combo_hash, item.pattern, item.origin, item.return_airport,
                    item.stopover_hub, item.vietnam_entry, item.vietnam_exit,
                    item.outbound_date, item.leg2_date, item.leg3_date,
                    item.vietnam_days, item.stopover_days, "OVER_BUDGET", outer_sum, total_cost, now_iso,
                ))
                if len(combo_batch) >= batch_limit:
                    _flush_combos()
                continue

            itinerary = Itinerary(
                pattern=item.pattern,
                origin=item.origin,
                return_airport=item.return_airport,
                stopover_hub=item.stopover_hub,
                vietnam_entry=item.vietnam_entry,
                vietnam_exit=item.vietnam_exit,
                outbound_date=item.outbound_date,
                return_arrival_date=best_l3.arrival_date,
                vietnam_days=item.vietnam_days,
                stopover_days=item.stopover_days,
                total_price=total_cost,
                legs=[best_l1, best_l2, best_l3],
            )

            filter_check = validate_all_filters(itinerary, cfg=self.cfg, filters=self.filters)
            if not filter_check.passed:
                combo_batch.append((
                    item.combo_hash, item.pattern, item.origin, item.return_airport,
                    item.stopover_hub, item.vietnam_entry, item.vietnam_exit,
                    item.outbound_date, item.leg2_date, item.leg3_date,
                    item.vietnam_days, item.stopover_days, "REJECTED_FILTER", outer_sum, total_cost, now_iso,
                ))
                if len(combo_batch) >= batch_limit:
                    _flush_combos()
                continue

            combo_batch.append((
                item.combo_hash, item.pattern, item.origin, item.return_airport,
                item.stopover_hub, item.vietnam_entry, item.vietnam_exit,
                item.outbound_date, item.leg2_date, item.leg3_date,
                item.vietnam_days, item.stopover_days, "VALID_DEAL", outer_sum, total_cost, now_iso,
            ))
            if len(combo_batch) >= batch_limit:
                _flush_combos()

            sig = itinerary.signature
            if sig in seen_signatures:
                continue
            seen_signatures.add(sig)

            itinerary.deep_links = generate_deep_links(itinerary)

            is_new, is_price_drop, _ = self.db.save_deal(itinerary, commit=False)
            valid_deals.append(itinerary)

            if is_new or is_price_drop:
                deals_to_notify.append(itinerary)

        _flush_combos()
        self.db.commit()

        valid_deals.sort(key=lambda x: x.total_price)
        deals_to_notify.sort(key=lambda x: x.total_price)

        valid_deals = valid_deals[:max_deals]
        deals_to_notify = deals_to_notify[:max_deals]

        self.db.finish_run(
            run_id=run_id,
            status="SUCCESS",
            deals_found=len(valid_deals),
            deals_notified=len(deals_to_notify),
            notes=f"Found {len(valid_deals)} valid deals (<= {self.cfg.max_price_eur} EUR).",
        )

        logger.info(
            f"Run #{run_id} finished: {len(valid_deals)} valid deals found, "
            f"{len(deals_to_notify)} new/dropped."
        )

        return valid_deals, deals_to_notify
