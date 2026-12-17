"""
Core Flight Search Engine with Parallel Prefetching and SQLite Caching.
Coordinates search planning, multi-threaded provider querying, leg caching,
filter evaluation, deal persistence, and notification triggering.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, date
import logging
from typing import List, Dict, Tuple, Optional, Set, Any

from config import config, SearchConfig
from database.db import Database
from database.models import Itinerary, FlightLeg, FlightSegment
from engine.deep_links import generate_deep_links
from engine.filters import validate_all_filters
from engine.search_planner import SearchPlanner, SearchPlanItem
from providers.base import FlightProvider
from providers.factory import get_flight_provider

logger = logging.getLogger(__name__)


class SearchEngine:
    def __init__(
        self,
        cfg: SearchConfig = config,
        db: Optional[Database] = None,
        provider: Optional[FlightProvider] = None,
        no_cache: bool = False,
    ):
        self.cfg = cfg
        self.db = db or Database(cfg.sqlite_db_path)
        self.provider = provider or get_flight_provider(cfg)
        self.planner = SearchPlanner(cfg)
        self.no_cache = no_cache
        self._mem_cache: Dict[str, List[FlightLeg]] = {}

    def _get_or_query_leg(self, origin: str, destination: str, travel_date: str) -> List[FlightLeg]:
        """Fetch flight leg from in-memory cache, SQLite cache, or query provider."""
        cache_key = f"leg:{origin}:{destination}:{travel_date}"

        # 1. Fast in-memory cache
        if cache_key in self._mem_cache:
            return self._mem_cache[cache_key]

        # 2. SQLite persistent cache (skipped if no_cache is active)
        if not self.no_cache:
            cached = self.db.get_cached_search(cache_key)
            if cached is not None:
                legs = []
                for item in cached:
                    segs = [FlightSegment(**s) for s in item.get("segments", [])]
                    leg = FlightLeg(
                        origin=item["origin"],
                        destination=item["destination"],
                        departure_date=item["departure_date"],
                        arrival_date=item["arrival_date"],
                        departure_time=item["departure_time"],
                        arrival_time=item["arrival_time"],
                        price=float(item["price"]),
                        segments=segs,
                    )
                    legs.append(leg)
                self._mem_cache[cache_key] = legs
                return legs

        # 3. Provider query (fallback or fresh live search)
        try:
            results = self.provider.search_leg(origin, destination, travel_date)
            serializable = [leg.to_dict() for leg in results]
            self.db.set_cached_search(cache_key, serializable, ttl_hours=self.cfg.cache_ttl_hours)
            self._mem_cache[cache_key] = results
            return results
        except Exception as e:
            logger.error(f"Error querying leg {origin}->{destination} on {travel_date}: {e}")
            return []

    def _prefetch_legs_parallel(self, unique_legs: List[Tuple[str, str, str]]) -> None:
        """Fetch uncached legs in parallel using a ThreadPoolExecutor."""
        # Find which legs are missing from cache
        missing_legs = []
        for orig, dest, dt in unique_legs:
            cache_key = f"leg:{orig}:{dest}:{dt}"
            if cache_key in self._mem_cache:
                continue
            if not self.no_cache:
                cached = self.db.get_cached_search(cache_key)
                if cached is not None:
                    # Load into memory cache
                    segs_list = []
                    for item in cached:
                        segs = [FlightSegment(**s) for s in item.get("segments", [])]
                        leg = FlightLeg(
                            origin=item["origin"],
                            destination=item["destination"],
                            departure_date=item["departure_date"],
                            arrival_date=item["arrival_date"],
                            departure_time=item["departure_time"],
                            arrival_time=item["arrival_time"],
                            price=float(item["price"]),
                            segments=segs,
                        )
                        segs_list.append(leg)
                    self._mem_cache[cache_key] = segs_list
                    continue
            missing_legs.append((orig, dest, dt))

        if not missing_legs:
            logger.info("Alle benötigten Flugstrecken befinden sich bereits im lokalen SQLite-Cache! ⚡")
            return

        workers = max(1, min(self.cfg.max_parallel_workers, 12))
        total_missing = len(missing_legs)
        logger.info(
            f"Lade {total_missing:,} noch ungespeicherte Flugstrecken parallel mit {workers} Workern herunter..."
        )

        def worker_fetch(orig: str, dest: str, dt: str) -> Tuple[str, str, str, List[FlightLeg]]:
            try:
                legs = self.provider.search_leg(orig, dest, dt)
                return orig, dest, dt, legs
            except Exception as e:
                logger.warning(f"Fehler beim Abruf von {orig}->{dest} am {dt}: {e}")
                return orig, dest, dt, []

        completed_count = 0
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(worker_fetch, o, d, dt) for o, d, dt in missing_legs]
            for future in as_completed(futures):
                orig, dest, dt, legs = future.result()
                cache_key = f"leg:{orig}:{dest}:{dt}"
                self._mem_cache[cache_key] = legs
                serializable = [leg.to_dict() for leg in legs]
                self.db.set_cached_search(cache_key, serializable, ttl_hours=self.cfg.cache_ttl_hours)
                completed_count += 1
                if completed_count % 150 == 0 or completed_count == total_missing:
                    pct = (completed_count / total_missing) * 100
                    logger.info(f"Paralleler Download: {completed_count:,}/{total_missing:,} Strecken fertig ({pct:.1f}%)...")

    def execute_search(self, max_deals: int = 50) -> Tuple[List[Itinerary], List[Itinerary]]:
        """
        Executes search across planned combinations.
        Returns:
            (all_deals_found, deals_to_notify)
        """
        run_id = self.db.start_run()
        logger.info(f"Starting flight search run #{run_id} using provider '{self.cfg.flight_provider}'...")

        plan = self.planner.generate_plan()
        logger.info(f"Generated {len(plan):,} candidate trip combinations to evaluate.")

        # 1. Collect all unique legs
        unique_legs_set: Set[Tuple[str, str, str]] = set()
        for item in plan:
            if item.pattern == "STOPOVER_OUTBOUND":
                unique_legs_set.add((item.origin, item.stopover_hub, item.outbound_date))
                unique_legs_set.add((item.stopover_hub, item.vietnam_entry, item.leg2_date))
                unique_legs_set.add((item.vietnam_exit, item.return_airport, item.leg3_date))
            else:
                unique_legs_set.add((item.origin, item.vietnam_entry, item.outbound_date))
                unique_legs_set.add((item.vietnam_exit, item.stopover_hub, item.leg2_date))
                unique_legs_set.add((item.stopover_hub, item.return_airport, item.leg3_date))

        # 2. Parallel prefetch of all uncached legs
        self._prefetch_legs_parallel(list(unique_legs_set))

        # 3. Assemble and evaluate itineraries in memory
        valid_deals: List[Itinerary] = []
        deals_to_notify: List[Itinerary] = []
        seen_signatures: Set[str] = set()

        total_items = len(plan)
        for idx, item in enumerate(plan, start=1):
            if item.pattern == "STOPOVER_OUTBOUND":
                l1_orig, l1_dest, l1_date = item.origin, item.stopover_hub, item.outbound_date
                l2_orig, l2_dest, l2_date = item.stopover_hub, item.vietnam_entry, item.leg2_date
                l3_orig, l3_dest, l3_date = item.vietnam_exit, item.return_airport, item.leg3_date
            else:
                l1_orig, l1_dest, l1_date = item.origin, item.vietnam_entry, item.outbound_date
                l2_orig, l2_dest, l2_date = item.vietnam_exit, item.stopover_hub, item.leg2_date
                l3_orig, l3_dest, l3_date = item.stopover_hub, item.return_airport, item.leg3_date

            legs1 = self._get_or_query_leg(l1_orig, l1_dest, l1_date)
            if not legs1:
                continue

            legs3 = self._get_or_query_leg(l3_orig, l3_dest, l3_date)
            if not legs3:
                continue

            best_l1 = min(legs1, key=lambda x: x.price)
            best_l3 = min(legs3, key=lambda x: x.price)

            # Early pruning: If Leg 1 + Leg 3 alone already exceeds budget, skip!
            if (best_l1.price + best_l3.price + 30.0) > self.cfg.max_price_eur:
                continue

            legs2 = self._get_or_query_leg(l2_orig, l2_dest, l2_date)
            if not legs2:
                continue

            best_l2 = min(legs2, key=lambda x: x.price)

            total_cost = round(best_l1.price + best_l2.price + best_l3.price, 2)
            if total_cost > self.cfg.max_price_eur:
                continue

            return_arrival_date = best_l3.arrival_date

            itinerary = Itinerary(
                pattern=item.pattern,
                origin=item.origin,
                return_airport=item.return_airport,
                stopover_hub=item.stopover_hub,
                vietnam_entry=item.vietnam_entry,
                vietnam_exit=item.vietnam_exit,
                outbound_date=item.outbound_date,
                return_arrival_date=return_arrival_date,
                vietnam_days=item.vietnam_days,
                stopover_days=item.stopover_days,
                total_price=total_cost,
                legs=[best_l1, best_l2, best_l3],
            )

            filter_check = validate_all_filters(itinerary, cfg=self.cfg)
            if not filter_check.passed:
                continue

            sig = itinerary.signature
            if sig in seen_signatures:
                continue
            seen_signatures.add(sig)

            itinerary.deep_links = generate_deep_links(itinerary)

            # Save in database (batch commit)
            is_new, is_price_drop, prev_price = self.db.save_deal(itinerary, commit=False)

            valid_deals.append(itinerary)

            if is_new or is_price_drop:
                deals_to_notify.append(itinerary)

        # Commit all saved deals to SQLite at once
        self.db.commit()

        # Sort by total price ascending
        valid_deals.sort(key=lambda x: x.total_price)
        deals_to_notify.sort(key=lambda x: x.total_price)

        valid_deals = valid_deals[:max_deals]
        deals_to_notify = deals_to_notify[:max_deals]

        self.db.finish_run(
            run_id=run_id,
            status="SUCCESS",
            deals_found=len(valid_deals),
            deals_notified=len(deals_to_notify),
            notes=f"Found {len(valid_deals)} valid deals (<= {self.cfg.max_price_eur} EUR)."
        )

        logger.info(
            f"Run #{run_id} finished: {len(valid_deals)} valid deals found, "
            f"{len(deals_to_notify)} new/dropped."
        )

        return valid_deals, deals_to_notify
