"""
Modular Flight Search Engine with Streaming Multi-Stage Prefetching, Top-N Leg Fallback,
Round-Trip & Multi-City Fare Comparison, and Batch Big-Data SQLite Analytics.

Memory Complexity: O(unique_legs + unique_roundtrips + analytics_batch_size + max_deals)
instead of materializing all combinatorial trip items in memory.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import heapq
import itertools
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
from engine.search_planner import LegSpec, RoundTripSpec, SearchPlanItem, SearchPlanner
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
        self._allowed_cache: Dict[LegSpec, List[FlightLeg]] = {}
        self._rt_cache: Dict[RoundTripSpec, Optional[float]] = {}
        self._mc_cache: Dict[str, Optional[float]] = {}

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

    def _allowed_legs_sorted(self, leg_spec: LegSpec) -> List[FlightLeg]:
        """Return policy-compliant FlightLegs for a (origin, dest, date) spec sorted by price ascending."""
        cached = self._allowed_cache.get(leg_spec)
        if cached is not None:
            return cached
        legs = self._get_or_query_leg(*leg_spec)
        allowed = sorted((leg for leg in legs if self._is_leg_allowed(leg)), key=lambda x: x.price)
        self._allowed_cache[leg_spec] = allowed
        return allowed

    def _cheapest_allowed_leg(self, leg_spec: LegSpec) -> Optional[FlightLeg]:
        """Return the cheapest policy-compliant FlightLeg for a (origin, dest, date) spec."""
        allowed = self._allowed_legs_sorted(leg_spec)
        return allowed[0] if allowed else None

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

    def _get_cached_roundtrip(self, rt_spec: Optional[RoundTripSpec]) -> Optional[float]:
        """Lookup prefetched round-trip fare from memory/SQLite cache using tuple key fast-path."""
        if rt_spec is None or not self.cfg.enable_roundtrip_pricing:
            return None
        if rt_spec in self._rt_cache:
            return self._rt_cache[rt_spec]
        if not self.no_cache:
            cache_key = f"rt:{rt_spec[0]}:{rt_spec[1]}:{rt_spec[2]}:{rt_spec[3]}"
            cached = self.db.get_cached_search(cache_key)
            if isinstance(cached, dict) and "price" in cached:
                val = float(cached["price"]) if cached["price"] is not None else None
                self._rt_cache[rt_spec] = val
                return val
        return None

    def _get_or_query_multi_city_price(self, slices: List[Dict[str, str]]) -> Optional[float]:
        """Lookup or query combined multi-city fare with memory + SQLite cache."""
        if not self.cfg.enable_multi_city_pricing or not slices:
            return None
        key_body = "|".join(f"{s['origin']}-{s['destination']}@{s['date']}" for s in slices)
        cache_key = f"mc:{key_body}"
        if cache_key in self._mc_cache:
            return self._mc_cache[cache_key]
        if not self.no_cache:
            cached = self.db.get_cached_search(cache_key)
            if isinstance(cached, dict) and "price" in cached:
                val = float(cached["price"]) if cached["price"] is not None else None
                self._mc_cache[cache_key] = val
                return val
        try:
            price = self.provider.search_multi_city_price(slices)
            self.db.set_cached_search(cache_key, {"price": price}, ttl_hours=self.cfg.cache_ttl_hours)
            self._mc_cache[cache_key] = price
            return price
        except Exception as e:
            logger.warning(f"Failed querying multi-city fare for {key_body}: {e}")
            self._mc_cache[cache_key] = None
            return None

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

        workers = max(1, min(self.cfg.max_parallel_workers, 128))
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
        cache_batch: List[Tuple[str, Any]] = []
        batch_limit = max(50, self.cfg.analytics_batch_size)
        now_iso = datetime.now().isoformat()

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(worker_fetch, o, d, dt) for o, d, dt in missing_legs]
            for future in as_completed(futures):
                orig, dest, dt, legs = future.result()
                cache_key = f"leg:{orig}:{dest}:{dt}"
                self._mem_cache[cache_key] = legs
                self._allowed_cache.pop((orig, dest, dt), None)
                cache_batch.append((cache_key, [leg.to_dict() for leg in legs]))

                if legs:
                    cheapest = min(legs, key=lambda x: x.price)
                    best_airline = cheapest.segments[0].airline_code if cheapest.segments else ""
                    stops = len(cheapest.layover_airports)
                    duration = sum((s.duration_minutes or 0) for s in cheapest.segments)
                    obs_batch.append((
                        orig, dest, dt, cheapest.price, len(legs),
                        best_airline, stops, duration, self.cfg.flight_provider, now_iso,
                    ))

                if len(cache_batch) >= batch_limit:
                    self.db.set_cached_search_batch(cache_batch, ttl_hours=self.cfg.cache_ttl_hours, commit=False)
                    cache_batch.clear()
                    if obs_batch:
                        self.db.record_leg_observations_batch(obs_batch, commit=False)
                        obs_batch.clear()
                    self.db.commit()

                completed_count += 1
                if completed_count % 250 == 0 or completed_count == total_missing:
                    pct = (completed_count / total_missing) * 100
                    logger.info(
                        f"Parallel prefetch ({stage_label}): {completed_count:,}/{total_missing:,} ({pct:.1f}%)..."
                    )

        if cache_batch:
            self.db.set_cached_search_batch(cache_batch, ttl_hours=self.cfg.cache_ttl_hours, commit=False)
        if obs_batch:
            self.db.record_leg_observations_batch(obs_batch, commit=False)
        self.db.commit()

    def _prefetch_roundtrips_parallel(self, unique_rts: List[RoundTripSpec]) -> None:
        """Fetch uncached round-trip fares in parallel and record time-series observations."""
        if not unique_rts or not self.cfg.enable_roundtrip_pricing:
            return

        missing_rts: List[RoundTripSpec] = []
        for spec in unique_rts:
            if spec in self._rt_cache:
                continue
            if not self.no_cache:
                cache_key = f"rt:{spec[0]}:{spec[1]}:{spec[2]}:{spec[3]}"
                cached = self.db.get_cached_search(cache_key)
                if isinstance(cached, dict) and "price" in cached:
                    self._rt_cache[spec] = float(cached["price"]) if cached["price"] is not None else None
                    continue
            missing_rts.append(spec)

        if not missing_rts:
            return

        workers = max(1, min(self.cfg.max_parallel_workers, 128))
        logger.info(
            f"Prefetching {len(missing_rts):,} uncached round-trip fares in parallel with {workers} workers..."
        )

        def worker_rt(orig: str, dest: str, out_dt: str, ret_dt: str) -> Tuple[str, str, str, str, Optional[float]]:
            try:
                fare = self.provider.search_roundtrip(orig, dest, out_dt, ret_dt)
                return orig, dest, out_dt, ret_dt, fare
            except Exception as e:
                logger.warning(f"Failed fetching roundtrip {orig}<->{dest} ({out_dt}/{ret_dt}): {e}")
                return orig, dest, out_dt, ret_dt, None

        obs_batch: List[Tuple[Any, ...]] = []
        cache_batch: List[Tuple[str, Any]] = []
        batch_limit = max(50, self.cfg.analytics_batch_size)
        now_iso = datetime.now().isoformat()

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(worker_rt, o, d, out_dt, ret_dt) for o, d, out_dt, ret_dt in missing_rts]
            for future in as_completed(futures):
                orig, dest, out_dt, ret_dt, fare = future.result()
                spec = (orig, dest, out_dt, ret_dt)
                cache_key = f"rt:{orig}:{dest}:{out_dt}:{ret_dt}"
                self._rt_cache[spec] = fare
                cache_batch.append((cache_key, {"price": fare}))
                if fare is not None:
                    obs_batch.append((orig, dest, out_dt, ret_dt, fare, self.cfg.flight_provider, now_iso))

                if len(cache_batch) >= batch_limit:
                    self.db.set_cached_search_batch(cache_batch, ttl_hours=self.cfg.cache_ttl_hours, commit=False)
                    cache_batch.clear()
                    if obs_batch:
                        self.db.record_roundtrip_observations_batch(obs_batch, commit=False)
                        obs_batch.clear()
                    self.db.commit()

        if cache_batch:
            self.db.set_cached_search_batch(cache_batch, ttl_hours=self.cfg.cache_ttl_hours, commit=False)
        if obs_batch:
            self.db.record_roundtrip_observations_batch(obs_batch, commit=False)
        self.db.commit()

    def _compute_effective_price(
        self,
        chosen_legs: Sequence[FlightLeg],
        rt_outer_price: Optional[float],
    ) -> Tuple[float, str, float]:
        """
        Compare separate one-way sum vs. symmetric outer round-trip + inner connectors.
        Returns: (effective_total_price, pricing_mode, one_way_total_price)
        """
        one_way_total = round(sum(leg.price for leg in chosen_legs), 2)
        if rt_outer_price is not None:
            inner_sum = round(sum(leg.price for leg in chosen_legs[1:-1]), 2)
            rt_combo_total = round(rt_outer_price + inner_sum, 2)
            if rt_combo_total < one_way_total:
                mode = "ROUNDTRIP_DIRECT" if len(chosen_legs) == 2 else "ROUNDTRIP_HUB_COMBO"
                return rt_combo_total, mode, one_way_total
        return one_way_total, "ONE_WAY_SUM", one_way_total

    def _select_best_valid_itinerary(
        self,
        item: SearchPlanItem,
        leg_candidate_lists: Sequence[List[FlightLeg]],
        rt_outer_price: Optional[float],
        price_ceiling: Optional[float] = None,
    ) -> Tuple[Optional[Itinerary], str, float, str, float, Optional[Itinerary]]:
        """
        Evaluate top-N candidate leg combinations in ascending price order and return the
        cheapest policy-compliant, chronologically valid itinerary.
        When `price_ceiling` > `max_price_eur` (used for multi-city fare rescue), also returns
        the cheapest non-budget-compliant itinerary that passes all non-price filters.
        Returns: (valid_itinerary, status, best_eff_price, best_mode, best_ow_price, near_miss_itinerary)
        """
        cap = max(1, self.cfg.max_leg_candidates_per_slice)
        trimmed = [cands[:cap] for cands in leg_candidate_lists]

        # O(1) Fast-Path: test the single cheapest leg per slice first without building Cartesian product
        cheapest_legs = [c[0] for c in trimmed]
        first_eff_price, first_mode, first_ow_price = self._compute_effective_price(cheapest_legs, rt_outer_price)
        if first_eff_price <= self.cfg.max_price_eur:
            fast_itin = Itinerary(
                pattern=item.pattern,
                origin=item.origin,
                return_airport=item.return_airport,
                stopover_hub=item.stopover_hub,
                second_stopover_hub=item.second_stopover_hub,
                vietnam_entry=item.vietnam_entry,
                vietnam_exit=item.vietnam_exit,
                outbound_date=item.outbound_date,
                return_arrival_date=cheapest_legs[-1].arrival_date,
                vietnam_days=item.vietnam_days,
                stopover_days=item.stopover_days,
                second_stopover_days=item.second_stopover_days,
                total_price=first_eff_price,
                legs=cheapest_legs,
                pricing_mode=first_mode,
                one_way_total_price=first_ow_price,
                roundtrip_outer_price=rt_outer_price,
            )
            if validate_all_filters(fast_itin, cfg=self.cfg, filters=self.filters).passed:
                return fast_itin, "VALID_DEAL", first_eff_price, first_mode, first_ow_price, None

        # Fallback path: build bounded Cartesian product only when cheapest combo failed a filter or budget
        combos = list(itertools.product(*trimmed))
        combos.sort(key=lambda legs_tuple: sum(l.price for l in legs_tuple))

        first_failure_status = "REJECTED_FILTER"
        near_miss: Optional[Itinerary] = None
        non_price_filters = [f for f in self.filters if f.__name__ != "validate_price_limit"]

        for idx, legs_tuple in enumerate(combos):
            chosen_legs = list(legs_tuple)
            eff_price, pricing_mode, ow_total = self._compute_effective_price(chosen_legs, rt_outer_price)

            if idx == 0:
                first_eff_price = eff_price
                first_mode = pricing_mode
                first_ow_price = ow_total

            itinerary = Itinerary(
                pattern=item.pattern,
                origin=item.origin,
                return_airport=item.return_airport,
                stopover_hub=item.stopover_hub,
                second_stopover_hub=item.second_stopover_hub,
                vietnam_entry=item.vietnam_entry,
                vietnam_exit=item.vietnam_exit,
                outbound_date=item.outbound_date,
                return_arrival_date=chosen_legs[-1].arrival_date,
                vietnam_days=item.vietnam_days,
                stopover_days=item.stopover_days,
                second_stopover_days=item.second_stopover_days,
                total_price=eff_price,
                legs=chosen_legs,
                pricing_mode=pricing_mode,
                one_way_total_price=ow_total,
                roundtrip_outer_price=rt_outer_price,
            )

            if eff_price > self.cfg.max_price_eur:
                if idx == 0:
                    first_failure_status = "OVER_BUDGET"
                if (
                    near_miss is None
                    and price_ceiling is not None
                    and eff_price <= price_ceiling
                    and validate_all_filters(itinerary, cfg=self.cfg, filters=non_price_filters).passed
                ):
                    near_miss = itinerary
                if rt_outer_price is None and (price_ceiling is None or eff_price > price_ceiling):
                    break
                continue

            filter_check = validate_all_filters(itinerary, cfg=self.cfg, filters=self.filters)
            if filter_check.passed:
                return itinerary, "VALID_DEAL", eff_price, pricing_mode, ow_total, None

        return None, first_failure_status, first_eff_price, first_mode, first_ow_price, near_miss

    def execute_search(self, max_deals: int = 50) -> Tuple[List[Itinerary], List[Itinerary]]:
        """
        Executes memory-efficient streaming multi-stage search across all planned 2/3/4-leg combinations.
        Returns:
            (all_deals_found, deals_to_notify)
        """
        run_id = self.db.start_run()
        logger.info(f"Starting flight search run #{run_id} using provider '{self.cfg.flight_provider}'...")

        # Stage 1: Stream plan lazily to collect only unique outer legs + symmetric round-trips
        outer_legs: Set[LegSpec] = set()
        roundtrip_specs: Set[RoundTripSpec] = set()
        total_plan_count = 0
        for item in self.planner.iter_plan():
            total_plan_count += 1
            first_leg, last_leg = item.outer_leg_specs()
            outer_legs.add(first_leg)
            outer_legs.add(last_leg)
            if self.cfg.enable_roundtrip_pricing:
                rt_spec = item.roundtrip_outer_spec()
                if rt_spec is not None:
                    roundtrip_specs.add(rt_spec)

        logger.info(
            f"Streaming {total_plan_count:,} candidate trip combinations "
            f"({len(outer_legs):,} unique outer legs, {len(roundtrip_specs):,} unique round-trip pairs)."
        )

        self._prefetch_legs_parallel(list(outer_legs), stage_label="outer legs")
        if roundtrip_specs:
            self._prefetch_roundtrips_parallel(list(roundtrip_specs))

        # Stage 2: Streaming early price pruning (O(unique_inner_legs) memory, no unbounded candidate list)
        needed_inner_legs: Set[LegSpec] = set()
        combo_batch: List[Tuple[Any, ...]] = []
        obs_combo_batch: List[Tuple[Any, ...]] = []
        batch_limit = max(50, self.cfg.analytics_batch_size)
        now_iso = datetime.now().isoformat()
        surviving_count = 0

        def _flush_analytics() -> None:
            if combo_batch:
                self.db.upsert_route_combinations_batch(combo_batch, commit=False)
                combo_batch.clear()
            if obs_combo_batch:
                self.db.record_combination_observations_batch(obs_combo_batch, commit=False)
                obs_combo_batch.clear()

        def _record_combo(
            item: SearchPlanItem,
            status: str,
            outer_min: Optional[float],
            total_price: Optional[float],
            pricing_mode: str = "ONE_WAY_SUM",
            ow_total: Optional[float] = None,
            rt_outer: Optional[float] = None,
            mc_price: Optional[float] = None,
            ret_arrival_date: Optional[str] = None,
        ) -> None:
            combo_batch.append((
                item.combo_hash, item.pattern, item.origin, item.return_airport,
                item.stopover_hub, item.vietnam_entry, item.vietnam_exit,
                item.outbound_date, item.leg2_date, item.leg3_date,
                item.vietnam_days, item.stopover_days, status, outer_min, total_price,
                now_iso, item.leg_count, item.second_stopover_hub, item.second_stopover_days,
                item.leg4_date, pricing_mode, ow_total, rt_outer, mc_price, run_id,
            ))
            if self.cfg.record_all_combination_observations:
                obs_combo_batch.append((
                    run_id, item.combo_hash, item.pattern, item.leg_count,
                    item.origin, item.return_airport, item.stopover_hub, item.second_stopover_hub,
                    item.vietnam_entry, item.vietnam_exit, item.outbound_date, ret_arrival_date,
                    item.vietnam_days, item.stopover_days, item.second_stopover_days,
                    status, pricing_mode, ow_total, rt_outer, mc_price, total_price,
                    self.cfg.flight_provider, now_iso,
                ))
            if len(combo_batch) >= batch_limit:
                _flush_analytics()

        # Allow 35% outer-leg headroom when multi-city through-fare rescue is enabled
        outer_prune_limit = (
            round(self.cfg.max_price_eur * 1.35, 2)
            if self.cfg.enable_multi_city_pricing
            else self.cfg.max_price_eur
        )

        for item in self.planner.iter_plan():
            first_spec, last_spec = item.outer_leg_specs()
            first_cands = self._allowed_legs_sorted(first_spec)
            last_cands = self._allowed_legs_sorted(last_spec) if first_cands else []

            if not first_cands or not last_cands:
                _record_combo(item, "NO_OUTER_FLIGHTS", None, None)
                continue

            ow_outer = round(first_cands[0].price + last_cands[0].price, 2)
            rt_outer = self._get_cached_roundtrip(item.roundtrip_outer_spec())
            effective_outer = min(ow_outer, rt_outer) if rt_outer is not None else ow_outer

            if effective_outer > outer_prune_limit:
                _record_combo(item, "PRUNED_OUTER", effective_outer, None, rt_outer=rt_outer)
                continue

            surviving_count += 1
            for inner_spec in item.inner_leg_specs():
                needed_inner_legs.add(inner_spec)

        _flush_analytics()
        self.db.commit()

        logger.info(
            f"Pruned {total_plan_count - surviving_count:,}/{total_plan_count:,} combinations before connectors; "
            f"{len(needed_inner_legs):,} unique connector legs remaining."
        )

        # Stage 3: Prefetch only the surviving unique connector legs (Leg 2 / Leg 3)
        if needed_inner_legs:
            self._prefetch_legs_parallel(list(needed_inner_legs), stage_label="connector legs")

        # Stage 4: Streaming assembly, Top-N fallback, deduplication, and bounded Top-K heaps
        # Keep only bounded Top-K itineraries in RAM for big-data scalability
        top_deals_heap: List[Tuple[float, int, Itinerary]] = []
        top_notify_heap: List[Tuple[float, int, Itinerary]] = []
        near_miss_heap: List[Tuple[float, int, Itinerary]] = []
        heap_seq = 0
        seen_signatures: Set[str] = set()
        valid_deal_total_count = 0
        notify_total_count = 0
        mc_rescue_ceiling = outer_prune_limit if self.cfg.enable_multi_city_pricing else None

        def _push_bounded(heap: List[Tuple[float, int, Itinerary]], itin: Itinerary, limit: int) -> None:
            nonlocal heap_seq
            heap_seq += 1
            # Max-heap via negated price so we can evict the most expensive item in O(log K)
            entry = (-itin.total_price, heap_seq, itin)
            if len(heap) < limit:
                heapq.heappush(heap, entry)
            elif -heap[0][0] > itin.total_price:
                heapq.heapreplace(heap, entry)

        for item in self.planner.iter_plan():
            first_spec, last_spec = item.outer_leg_specs()
            first_cands = self._allowed_legs_sorted(first_spec)
            last_cands = self._allowed_legs_sorted(last_spec) if first_cands else []
            if not first_cands or not last_cands:
                continue

            ow_outer = round(first_cands[0].price + last_cands[0].price, 2)
            rt_outer = self._get_cached_roundtrip(item.roundtrip_outer_spec())
            effective_outer = min(ow_outer, rt_outer) if rt_outer is not None else ow_outer
            if effective_outer > outer_prune_limit:
                continue

            all_specs = item.leg_specs()
            leg_candidate_lists: List[List[FlightLeg]] = []
            missing_inner = False
            for spec in all_specs:
                cands = self._allowed_legs_sorted(spec)
                if not cands:
                    missing_inner = True
                    break
                leg_candidate_lists.append(cands)

            if missing_inner:
                _record_combo(item, "NO_CONNECTOR_FLIGHTS", effective_outer, None, rt_outer=rt_outer)
                continue

            itinerary, status, eff_price, pricing_mode, ow_total, near_miss = self._select_best_valid_itinerary(
                item, leg_candidate_lists, rt_outer, price_ceiling=mc_rescue_ceiling
            )

            if itinerary is None:
                if near_miss is not None:
                    _push_bounded(near_miss_heap, near_miss, max(1, self.cfg.multi_city_top_candidates))
                _record_combo(
                    item,
                    status,
                    effective_outer,
                    eff_price,
                    pricing_mode=pricing_mode,
                    ow_total=ow_total,
                    rt_outer=rt_outer,
                )
                continue

            sig = itinerary.signature
            if sig in seen_signatures:
                _record_combo(
                    item,
                    "VALID_DEAL",
                    effective_outer,
                    itinerary.total_price,
                    pricing_mode=itinerary.pricing_mode,
                    ow_total=itinerary.one_way_total_price,
                    rt_outer=rt_outer,
                    ret_arrival_date=itinerary.return_arrival_date,
                )
                continue
            seen_signatures.add(sig)

            itinerary.deep_links = generate_deep_links(itinerary)
            is_new, is_price_drop, _ = self.db.save_deal(itinerary, commit=False)
            valid_deal_total_count += 1
            _push_bounded(top_deals_heap, itinerary, max(1, max_deals))

            if is_new or is_price_drop:
                notify_total_count += 1
                _push_bounded(top_notify_heap, itinerary, max(1, max_deals))

            _record_combo(
                item,
                "VALID_DEAL",
                effective_outer,
                itinerary.total_price,
                pricing_mode=itinerary.pricing_mode,
                ow_total=itinerary.one_way_total_price,
                rt_outer=rt_outer,
                ret_arrival_date=itinerary.return_arrival_date,
            )

        _flush_analytics()
        self.db.commit()

        valid_deals = sorted((entry[2] for entry in top_deals_heap), key=lambda x: x.total_price)
        deals_to_notify = sorted((entry[2] for entry in top_notify_heap), key=lambda x: x.total_price)

        # Optional Stage 5: Compare top valid deals AND near-miss OVER_BUDGET candidates
        # against true combined multi-city through-fares so cheaper multi-city tickets are never missed.
        if self.cfg.enable_multi_city_pricing and (valid_deals or near_miss_heap):
            mc_limit = max(1, self.cfg.multi_city_top_candidates)
            updated_any = False
            for deal in valid_deals[:mc_limit]:
                slices = [
                    {"origin": leg.origin, "destination": leg.destination, "date": leg.departure_date}
                    for leg in deal.legs
                ]
                mc_fare = self._get_or_query_multi_city_price(slices)
                if mc_fare is not None:
                    deal.multi_city_price = mc_fare
                    if mc_fare < deal.total_price:
                        deal.total_price = round(mc_fare, 2)
                        deal.pricing_mode = "MULTI_CITY_TICKET"
                        self.db.save_deal(deal, commit=False)
                        updated_any = True

            # Rescue near-miss candidates whose combined multi-city fare falls within max_price_eur
            near_misses = sorted((entry[2] for entry in near_miss_heap), key=lambda x: x.total_price)
            for candidate in near_misses[:mc_limit]:
                slices = [
                    {"origin": leg.origin, "destination": leg.destination, "date": leg.departure_date}
                    for leg in candidate.legs
                ]
                mc_fare = self._get_or_query_multi_city_price(slices)
                if mc_fare is not None and mc_fare <= self.cfg.max_price_eur:
                    candidate.multi_city_price = mc_fare
                    candidate.total_price = round(mc_fare, 2)
                    candidate.pricing_mode = "MULTI_CITY_TICKET"
                    if validate_all_filters(candidate, cfg=self.cfg, filters=self.filters).passed:
                        sig = candidate.signature
                        if sig not in seen_signatures:
                            seen_signatures.add(sig)
                            candidate.deep_links = generate_deep_links(candidate)
                            is_new, is_price_drop, _ = self.db.save_deal(candidate, commit=False)
                            valid_deal_total_count += 1
                            valid_deals.append(candidate)
                            if is_new or is_price_drop:
                                notify_total_count += 1
                                deals_to_notify.append(candidate)
                            updated_any = True

            if updated_any:
                self.db.commit()
                valid_deals.sort(key=lambda x: x.total_price)
                deals_to_notify.sort(key=lambda x: x.total_price)
                valid_deals = valid_deals[:max_deals]
                deals_to_notify = deals_to_notify[:max_deals]

        self.db.finish_run(
            run_id=run_id,
            status="SUCCESS",
            deals_found=valid_deal_total_count,
            deals_notified=notify_total_count,
            notes=(
                f"Found {valid_deal_total_count} valid deals (<= {self.cfg.max_price_eur} EUR) "
                f"across {total_plan_count:,} evaluated combinations."
            ),
        )

        logger.info(
            f"Run #{run_id} finished: {valid_deal_total_count} valid deals found "
            f"(returning top {len(valid_deals)}), {notify_total_count} new/dropped."
        )

        return valid_deals, deals_to_notify
