"""
SQLite Database manager for caching, deal persistence, and notification tracking.
"""

import csv
from datetime import datetime, timedelta
import json
import logging
import os
import sqlite3
from typing import List, Optional, Sequence, Tuple, Dict, Any

from database.airport_catalog import AIRPORT_RECORDS, haversine_km
from database.models import Itinerary

logger = logging.getLogger(__name__)


class Database:
    def __init__(
        self,
        db_path: str = "flights.db",
        cache_size_mb: Optional[int] = None,
        mmap_size_mb: Optional[int] = None,
    ):
        self.db_path = db_path
        self.cache_size_mb = cache_size_mb if cache_size_mb is not None else int(os.getenv("SQLITE_CACHE_SIZE_MB", "256"))
        self.mmap_size_mb = mmap_size_mb if mmap_size_mb is not None else int(os.getenv("SQLITE_MMAP_SIZE_MB", "1024"))
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def close(self) -> None:
        if getattr(self, "_conn", None):
            self._conn.close()
            self._conn = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _init_db(self) -> None:
        """Create tables and indices if they do not exist."""
        cursor = self._conn.cursor()

        # Performance tuning for SQLite (multi-core Linux / Big-Data batch workload)
        cache_kb = max(16, self.cache_size_mb) * 1024
        mmap_bytes = max(0, self.mmap_size_mb) * 1024 * 1024
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA synchronous = NORMAL")
        cursor.execute("PRAGMA temp_store = MEMORY")
        cursor.execute(f"PRAGMA cache_size = -{cache_kb}")
        if mmap_bytes > 0:
            cursor.execute(f"PRAGMA mmap_size = {mmap_bytes}")
        cursor.execute("PRAGMA busy_timeout = 30000")
        cursor.execute("PRAGMA wal_autocheckpoint = 4000")

        # Deals table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS deals (
                signature TEXT PRIMARY KEY,
                total_price REAL NOT NULL,
                previous_price REAL,
                origin TEXT NOT NULL,
                return_airport TEXT NOT NULL,
                stopover_hub TEXT NOT NULL,
                vietnam_entry TEXT NOT NULL,
                vietnam_exit TEXT NOT NULL,
                pattern TEXT NOT NULL,
                outbound_date TEXT NOT NULL,
                return_arrival_date TEXT NOT NULL,
                vietnam_days INTEGER NOT NULL,
                stopover_days INTEGER NOT NULL,
                raw_json TEXT NOT NULL,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                notified_at TEXT,
                notified_price REAL
            )
        """)

        # Price history
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS price_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                signature TEXT NOT NULL,
                price REAL NOT NULL,
                recorded_at TEXT NOT NULL,
                FOREIGN KEY(signature) REFERENCES deals(signature)
            )
        """)

        # Search cache table (for intermediate legs / API calls)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS search_cache (
                cache_key TEXT PRIMARY KEY,
                cached_data TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )
        """)

        # Search execution runs
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS search_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL,
                deals_found INTEGER DEFAULT 0,
                deals_notified INTEGER DEFAULT 0,
                notes TEXT
            )
        """)

        # Dimension table: geo-referenced airports (DACH origins + global hubs/destinations)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS airports (
                iata TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                city TEXT NOT NULL,
                country TEXT NOT NULL,
                region TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                is_origin_candidate INTEGER NOT NULL DEFAULT 0,
                is_stopover_hub INTEGER NOT NULL DEFAULT 0
            )
        """)

        # Combination index table: tracks planned & evaluated 2/3/4-leg combinations
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS route_combinations (
                combo_hash TEXT PRIMARY KEY,
                pattern TEXT NOT NULL,
                origin TEXT NOT NULL,
                return_airport TEXT NOT NULL,
                stopover_hub TEXT NOT NULL,
                dest_entry TEXT NOT NULL,
                dest_exit TEXT NOT NULL,
                outbound_date TEXT NOT NULL,
                leg2_date TEXT NOT NULL,
                leg3_date TEXT NOT NULL,
                stay_days INTEGER NOT NULL,
                stopover_days INTEGER NOT NULL,
                status TEXT NOT NULL,
                outer_min_price REAL,
                total_price REAL,
                last_evaluated_at TEXT NOT NULL,
                leg_count INTEGER NOT NULL DEFAULT 3,
                second_stopover_hub TEXT NOT NULL DEFAULT '',
                second_stopover_days INTEGER NOT NULL DEFAULT 0,
                leg4_date TEXT NOT NULL DEFAULT '',
                pricing_mode TEXT NOT NULL DEFAULT 'ONE_WAY_SUM',
                one_way_total_price REAL,
                roundtrip_outer_price REAL,
                multi_city_price REAL,
                run_id INTEGER
            )
        """)

        # Backward-compatible schema migrations for cached SQLite databases
        self._ensure_columns(
            cursor,
            "route_combinations",
            {
                "leg_count": "INTEGER NOT NULL DEFAULT 3",
                "second_stopover_hub": "TEXT NOT NULL DEFAULT ''",
                "second_stopover_days": "INTEGER NOT NULL DEFAULT 0",
                "leg4_date": "TEXT NOT NULL DEFAULT ''",
                "pricing_mode": "TEXT NOT NULL DEFAULT 'ONE_WAY_SUM'",
                "one_way_total_price": "REAL",
                "roundtrip_outer_price": "REAL",
                "multi_city_price": "REAL",
                "run_id": "INTEGER",
            },
        )

        # Append-only analytical fact table: leg-level price time series for Big-Data analytics
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS leg_price_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                travel_date TEXT NOT NULL,
                min_price REAL NOT NULL,
                offer_count INTEGER NOT NULL,
                best_airline TEXT,
                stops INTEGER,
                duration_minutes INTEGER,
                provider TEXT NOT NULL,
                observed_at TEXT NOT NULL
            )
        """)

        # Append-only analytical fact table: round-trip long-haul price time series
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS roundtrip_price_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                outbound_date TEXT NOT NULL,
                return_date TEXT NOT NULL,
                roundtrip_price REAL NOT NULL,
                provider TEXT NOT NULL,
                observed_at TEXT NOT NULL
            )
        """)

        # Append-only analytical fact table: full combination pricing time series per run
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS combination_price_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER,
                combo_hash TEXT NOT NULL,
                pattern TEXT NOT NULL,
                leg_count INTEGER NOT NULL,
                origin TEXT NOT NULL,
                return_airport TEXT NOT NULL,
                stopover_hub TEXT NOT NULL,
                second_stopover_hub TEXT NOT NULL DEFAULT '',
                dest_entry TEXT NOT NULL,
                dest_exit TEXT NOT NULL,
                outbound_date TEXT NOT NULL,
                return_arrival_date TEXT,
                stay_days INTEGER NOT NULL,
                stopover_days INTEGER NOT NULL,
                second_stopover_days INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                pricing_mode TEXT NOT NULL,
                one_way_total_price REAL,
                roundtrip_outer_price REAL,
                multi_city_price REAL,
                effective_total_price REAL,
                provider TEXT NOT NULL,
                observed_at TEXT NOT NULL
            )
        """)

        # Indices
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_deals_price ON deals(total_price)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_deals_outbound ON deals(outbound_date)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_cache_expires ON search_cache(expires_at)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_airports_origin ON airports(is_origin_candidate, country)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_airports_hub_geo ON airports(is_stopover_hub, lat, lon)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_combos_route ON route_combinations(origin, dest_entry, stopover_hub)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_combos_status_price ON route_combinations(status, total_price)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_combos_pattern_pricing ON route_combinations(pattern, pricing_mode, total_price)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_leg_obs_route_date ON leg_price_observations(origin, destination, travel_date, observed_at)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_rt_obs_route_dates ON roundtrip_price_observations(origin, destination, outbound_date, return_date, observed_at)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_combo_obs_run_pattern ON combination_price_observations(run_id, pattern, status)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_combo_obs_route_time ON combination_price_observations(origin, dest_entry, stopover_hub, observed_at)")

        # Analytical SQL Views for direct BI / DuckDB / SQLite reporting
        cursor.execute("""
            CREATE VIEW IF NOT EXISTS v_pattern_price_comparison AS
            SELECT
                pattern,
                pricing_mode,
                COUNT(*) AS evaluated_combinations,
                SUM(CASE WHEN status = 'VALID_DEAL' THEN 1 ELSE 0 END) AS valid_deals,
                MIN(total_price) AS min_total_price,
                ROUND(AVG(total_price), 2) AS avg_total_price,
                MAX(total_price) AS max_total_price,
                ROUND(AVG(
                    CASE
                        WHEN one_way_total_price IS NOT NULL AND total_price IS NOT NULL
                        THEN one_way_total_price - total_price
                        ELSE 0.0
                    END
                ), 2) AS avg_savings_vs_one_way
            FROM route_combinations
            GROUP BY pattern, pricing_mode
        """)

        cursor.execute("""
            CREATE VIEW IF NOT EXISTS v_stopover_hub_analytics AS
            SELECT
                rc.stopover_hub,
                a.city AS hub_city,
                a.country AS hub_country,
                a.lat AS hub_lat,
                a.lon AS hub_lon,
                COUNT(*) AS evaluated_combinations,
                SUM(CASE WHEN rc.status = 'VALID_DEAL' THEN 1 ELSE 0 END) AS valid_deals,
                MIN(rc.total_price) AS min_total_price,
                ROUND(AVG(rc.total_price), 2) AS avg_total_price
            FROM route_combinations rc
            LEFT JOIN airports a ON rc.stopover_hub = a.iata
            WHERE rc.stopover_hub != ''
            GROUP BY rc.stopover_hub, a.city, a.country, a.lat, a.lon
        """)

        # Seed / sync geo-referenced airport catalog in batch
        cursor.executemany("""
            INSERT OR IGNORE INTO airports (
                iata, name, city, country, region, lat, lon,
                is_origin_candidate, is_stopover_hub
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            (
                rec.iata, rec.name, rec.city, rec.country, rec.region,
                rec.lat, rec.lon, int(rec.is_origin_candidate), int(rec.is_stopover_hub),
            )
            for rec in AIRPORT_RECORDS
        ])

        self._conn.commit()

    @staticmethod
    def _ensure_columns(cursor: sqlite3.Cursor, table_name: str, columns: Dict[str, str]) -> None:
        """Safely add missing columns to an existing SQLite table for backward compatibility."""
        cursor.execute(f"PRAGMA table_info({table_name})")
        existing = {row["name"] for row in cursor.fetchall()}
        for col_name, col_def in columns.items():
            if col_name not in existing:
                cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")

    # --------------------------------------------------------------------------
    # Deal Persistence & Deduplication
    # --------------------------------------------------------------------------

    def commit(self) -> None:
        if self._conn:
            self._conn.commit()

    def save_deal(self, itinerary: Itinerary, commit: bool = True) -> Tuple[bool, bool, Optional[float]]:
        """
        Saves or updates an itinerary deal.
        Returns:
            is_new: True if this deal was never seen before.
            is_price_drop: True if price dropped by >= 10 EUR compared to notified/previous.
            previous_price: The previous recorded price if any.
        """
        now_iso = datetime.now().isoformat()
        sig = itinerary.signature
        current_price = itinerary.total_price

        cursor = self._conn.cursor()
        cursor.execute("SELECT total_price, notified_price, notified_at FROM deals WHERE signature = ?", (sig,))
        row = cursor.fetchone()

        is_new = False
        is_price_drop = False
        previous_price = None

        if row is None:
            # Brand new deal
            is_new = True
            cursor.execute("""
                INSERT INTO deals (
                    signature, total_price, previous_price, origin, return_airport,
                    stopover_hub, vietnam_entry, vietnam_exit, pattern,
                    outbound_date, return_arrival_date, vietnam_days, stopover_days,
                    raw_json, first_seen, last_seen, notified_at, notified_price
                ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)
            """, (
                sig, current_price, itinerary.origin, itinerary.return_airport,
                itinerary.stopover_hub, itinerary.vietnam_entry, itinerary.vietnam_exit,
                itinerary.pattern, itinerary.outbound_date, itinerary.return_arrival_date,
                itinerary.vietnam_days, itinerary.stopover_days,
                itinerary.to_json(), now_iso, now_iso
            ))
        else:
            # Existing deal
            old_price = row["total_price"]
            previous_price = old_price
            last_notified_price = row["notified_price"]

            # Price drop if current price is at least 10 EUR cheaper than last notified price (or old price)
            baseline_price = last_notified_price if last_notified_price is not None else old_price
            if (baseline_price - current_price) >= 10.0:
                is_price_drop = True

            cursor.execute("""
                UPDATE deals
                SET total_price = ?,
                    previous_price = ?,
                    raw_json = ?,
                    last_seen = ?
                WHERE signature = ?
            """, (current_price, old_price, itinerary.to_json(), now_iso, sig))

        # Record price history point
        cursor.execute("""
            INSERT INTO price_history (signature, price, recorded_at)
            VALUES (?, ?, ?)
        """, (sig, current_price, now_iso))

        if commit:
            self._conn.commit()
        return is_new, is_price_drop, previous_price

    def mark_notified(self, signatures: List[str]) -> None:
        """Mark deals as notified with current timestamp and price."""
        if not signatures:
            return
        now_iso = datetime.now().isoformat()
        cursor = self._conn.cursor()
        for sig in signatures:
            cursor.execute("""
                UPDATE deals
                SET notified_at = ?,
                    notified_price = total_price
                WHERE signature = ?
            """, (now_iso, sig))
        self._conn.commit()

    def get_best_deals(self, max_price: float = 800.0, limit: int = 50) -> List[Dict[str, Any]]:
        """Fetch all active deals below max_price, ordered by price ascending."""
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT * FROM deals
            WHERE total_price <= ?
            ORDER BY total_price ASC
            LIMIT ?
        """, (max_price, limit))
        rows = cursor.fetchall()
        return [dict(r) for r in rows]

    # --------------------------------------------------------------------------
    # Cache Layer
    # --------------------------------------------------------------------------

    def get_cached_search(self, cache_key: str) -> Optional[Any]:
        """Fetch cached data if not expired."""
        now_iso = datetime.now().isoformat()
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT cached_data FROM search_cache
            WHERE cache_key = ? AND expires_at > ?
        """, (cache_key, now_iso))
        row = cursor.fetchone()
        if row:
            try:
                return json.loads(row["cached_data"])
            except Exception as e:
                logger.warning(f"Error decoding cached data for key {cache_key}: {e}")
                return None
        return None

    def set_cached_search(self, cache_key: str, data: Any, ttl_hours: int = 12, commit: bool = True) -> None:
        """Store search result into cache with TTL."""
        now = datetime.now()
        created_at = now.isoformat()
        expires_at = (now + timedelta(hours=ttl_hours)).isoformat()
        data_json = json.dumps(data)

        cursor = self._conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO search_cache (cache_key, cached_data, created_at, expires_at)
            VALUES (?, ?, ?, ?)
        """, (cache_key, data_json, created_at, expires_at))
        if commit:
            self._conn.commit()

    def set_cached_search_batch(
        self,
        entries: Sequence[Tuple[str, Any]],
        ttl_hours: int = 12,
        commit: bool = True,
    ) -> int:
        """Batch-store multiple search cache entries in a single transaction to eliminate per-leg fsync stalls."""
        if not entries:
            return 0
        now = datetime.now()
        created_at = now.isoformat()
        expires_at = (now + timedelta(hours=ttl_hours)).isoformat()
        rows = [(k, json.dumps(v), created_at, expires_at) for k, v in entries]
        cursor = self._conn.cursor()
        cursor.executemany("""
            INSERT OR REPLACE INTO search_cache (cache_key, cached_data, created_at, expires_at)
            VALUES (?, ?, ?, ?)
        """, rows)
        if commit:
            self._conn.commit()
        return len(rows)

    def clear_cache(self) -> int:
        """Clear all search cache entries immediately."""
        cursor = self._conn.cursor()
        cursor.execute("DELETE FROM search_cache")
        count = cursor.rowcount
        self._conn.commit()
        return count

    def clean_expired_cache(self) -> None:
        """Remove expired cache items."""
        now_iso = datetime.now().isoformat()
        cursor = self._conn.cursor()
        cursor.execute("DELETE FROM search_cache WHERE expires_at <= ?", (now_iso,))
        self._conn.commit()

    # --------------------------------------------------------------------------
    # Run Logging
    # --------------------------------------------------------------------------

    def start_run(self) -> int:
        now_iso = datetime.now().isoformat()
        cursor = self._conn.cursor()
        cursor.execute("""
            INSERT INTO search_runs (started_at, status)
            VALUES (?, 'RUNNING')
        """, (now_iso,))
        run_id = cursor.lastrowid
        self._conn.commit()
        return run_id

    def finish_run(self, run_id: int, status: str, deals_found: int, deals_notified: int, notes: str = "") -> None:
        now_iso = datetime.now().isoformat()
        cursor = self._conn.cursor()
        cursor.execute("""
            UPDATE search_runs
            SET finished_at = ?,
                status = ?,
                deals_found = ?,
                deals_notified = ?,
                notes = ?
            WHERE id = ?
        """, (now_iso, status, deals_found, deals_notified, notes, run_id))
        self._conn.commit()

    # --------------------------------------------------------------------------
    # Airport Dimension, Combination Index & Analytical Time-Series Storage
    # --------------------------------------------------------------------------

    def get_origin_airports(self) -> List[str]:
        """Return all registered DACH origin candidate IATA codes from SQLite."""
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT iata FROM airports
            WHERE is_origin_candidate = 1
            ORDER BY iata ASC
        """)
        return [row["iata"] for row in cursor.fetchall()]

    def find_nearby_stopover_hubs(
        self,
        destinations: Sequence[str],
        max_distance_km: float = 3000.0,
        min_distance_km: float = 300.0,
        forbidden: Optional[Sequence[str]] = None,
        limit: Optional[int] = None,
    ) -> List[str]:
        """
        Query the SQLite airports table to find stopover hubs geographically close
        to any configured destination airport (min_distance_km <= Haversine <= max_distance_km).
        """
        dest_codes = sorted({d.strip().upper() for d in destinations if d and d.strip()})
        if not dest_codes:
            return []

        cursor = self._conn.cursor()
        placeholders = ",".join("?" for _ in dest_codes)
        cursor.execute(
            f"SELECT iata, lat, lon FROM airports WHERE iata IN ({placeholders})",
            dest_codes,
        )
        dest_rows = cursor.fetchall()
        if not dest_rows:
            return []

        blocked = {f.strip().upper() for f in (forbidden or ())} | set(dest_codes)
        cursor.execute("SELECT iata, lat, lon FROM airports WHERE is_stopover_hub = 1")
        scored: List[Tuple[float, str]] = []
        for hub in cursor.fetchall():
            if hub["iata"] in blocked:
                continue
            min_dist = min(
                haversine_km(hub["lat"], hub["lon"], d["lat"], d["lon"])
                for d in dest_rows
            )
            if min_distance_km <= min_dist <= max_distance_km:
                scored.append((min_dist, hub["iata"]))

        scored.sort(key=lambda item: (item[0], item[1]))
        hubs = [iata for _, iata in scored]
        if limit is not None and limit > 0:
            return hubs[:limit]
        return hubs

    def upsert_route_combinations_batch(
        self,
        rows: Sequence[Tuple[Any, ...]],
        commit: bool = True,
    ) -> int:
        """
        Batch-upsert evaluated route combinations into SQLite using executemany.
        Accepts either legacy 16-tuples or extended 25-tuples:
        (combo_hash, pattern, origin, return_airport, stopover_hub, dest_entry,
         dest_exit, outbound_date, leg2_date, leg3_date, stay_days, stopover_days,
         status, outer_min_price, total_price, last_evaluated_at,
         [leg_count, second_stopover_hub, second_stopover_days, leg4_date,
          pricing_mode, one_way_total_price, roundtrip_outer_price, multi_city_price, run_id])
        """
        if not rows:
            return 0
        normalized_rows = []
        for r in rows:
            if len(r) == 16:
                normalized_rows.append(
                    r + (3, "", 0, "", "ONE_WAY_SUM", r[14], None, None, None)
                )
            else:
                normalized_rows.append(r)

        cursor = self._conn.cursor()
        cursor.executemany("""
            INSERT INTO route_combinations (
                combo_hash, pattern, origin, return_airport, stopover_hub,
                dest_entry, dest_exit, outbound_date, leg2_date, leg3_date,
                stay_days, stopover_days, status, outer_min_price, total_price,
                last_evaluated_at, leg_count, second_stopover_hub, second_stopover_days,
                leg4_date, pricing_mode, one_way_total_price, roundtrip_outer_price,
                multi_city_price, run_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(combo_hash) DO UPDATE SET
                status = excluded.status,
                outer_min_price = excluded.outer_min_price,
                total_price = excluded.total_price,
                last_evaluated_at = excluded.last_evaluated_at,
                leg_count = excluded.leg_count,
                second_stopover_hub = excluded.second_stopover_hub,
                second_stopover_days = excluded.second_stopover_days,
                leg4_date = excluded.leg4_date,
                pricing_mode = excluded.pricing_mode,
                one_way_total_price = excluded.one_way_total_price,
                roundtrip_outer_price = excluded.roundtrip_outer_price,
                multi_city_price = excluded.multi_city_price,
                run_id = excluded.run_id
        """, normalized_rows)
        if commit:
            self._conn.commit()
        return len(normalized_rows)

    def record_leg_observations_batch(
        self,
        rows: Sequence[Tuple[Any, ...]],
        commit: bool = True,
    ) -> int:
        """
        Batch-insert append-only leg price observations for Big-Data analytics.
        Each tuple must match:
        (origin, destination, travel_date, min_price, offer_count,
         best_airline, stops, duration_minutes, provider, observed_at)
        """
        if not rows:
            return 0
        cursor = self._conn.cursor()
        cursor.executemany("""
            INSERT INTO leg_price_observations (
                origin, destination, travel_date, min_price, offer_count,
                best_airline, stops, duration_minutes, provider, observed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, rows)
        if commit:
            self._conn.commit()
        return len(rows)

    def record_roundtrip_observations_batch(
        self,
        rows: Sequence[Tuple[Any, ...]],
        commit: bool = True,
    ) -> int:
        """
        Batch-insert append-only round-trip fare observations for Big-Data analytics.
        Each tuple must match:
        (origin, destination, outbound_date, return_date, roundtrip_price, provider, observed_at)
        """
        if not rows:
            return 0
        cursor = self._conn.cursor()
        cursor.executemany("""
            INSERT INTO roundtrip_price_observations (
                origin, destination, outbound_date, return_date, roundtrip_price, provider, observed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, rows)
        if commit:
            self._conn.commit()
        return len(rows)

    def record_combination_observations_batch(
        self,
        rows: Sequence[Tuple[Any, ...]],
        commit: bool = True,
    ) -> int:
        """
        Batch-insert append-only combination price observations for Big-Data time-series analytics.
        """
        if not rows:
            return 0
        cursor = self._conn.cursor()
        cursor.executemany("""
            INSERT INTO combination_price_observations (
                run_id, combo_hash, pattern, leg_count, origin, return_airport,
                stopover_hub, second_stopover_hub, dest_entry, dest_exit,
                outbound_date, return_arrival_date, stay_days, stopover_days,
                second_stopover_days, status, pricing_mode, one_way_total_price,
                roundtrip_outer_price, multi_city_price, effective_total_price,
                provider, observed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, rows)
        if commit:
            self._conn.commit()
        return len(rows)

    def export_analytics(
        self,
        output_dir: str,
        fmt: str = "jsonl",
        chunk_size: int = 5000,
    ) -> Dict[str, int]:
        """
        Stream-export analytical dimension & fact tables in O(chunk_size) memory
        to NDJSON (.jsonl) or CSV (.csv) for DuckDB, Polars, Spark, or Parquet pipelines.
        """
        os.makedirs(output_dir, exist_ok=True)
        tables = (
            "airports",
            "leg_price_observations",
            "roundtrip_price_observations",
            "route_combinations",
            "combination_price_observations",
            "deals",
        )
        exported_counts: Dict[str, int] = {}
        fmt_lower = fmt.lower()
        if fmt_lower not in ("jsonl", "csv"):
            raise ValueError(f"Unsupported export format '{fmt}'. Expected 'jsonl' or 'csv'.")

        cursor = self._conn.cursor()
        for table in tables:
            cursor.execute(f"SELECT * FROM {table}")
            col_names = [desc[0] for desc in cursor.description]
            out_path = os.path.join(output_dir, f"{table}.{fmt_lower}")
            row_count = 0

            with open(out_path, "w", encoding="utf-8", newline="") as f:
                if fmt_lower == "csv":
                    writer = csv.writer(f)
                    writer.writerow(col_names)
                    while True:
                        batch = cursor.fetchmany(chunk_size)
                        if not batch:
                            break
                        for row in batch:
                            writer.writerow([row[col] for col in col_names])
                            row_count += 1
                else:
                    while True:
                        batch = cursor.fetchmany(chunk_size)
                        if not batch:
                            break
                        for row in batch:
                            f.write(json.dumps({col: row[col] for col in col_names}, ensure_ascii=False) + "\n")
                            row_count += 1

            exported_counts[table] = row_count

        return exported_counts

    def get_analytics_summary(self) -> Dict[str, Any]:
        """Return compact analytical aggregates across airports, combinations, and observations."""
        cursor = self._conn.cursor()
        cursor.execute("SELECT COUNT(*) AS cnt FROM airports")
        airports_total = cursor.fetchone()["cnt"]

        cursor.execute("SELECT COUNT(*) AS cnt FROM airports WHERE is_origin_candidate = 1")
        origin_candidates = cursor.fetchone()["cnt"]

        cursor.execute("SELECT status, COUNT(*) AS cnt FROM route_combinations GROUP BY status")
        combos_by_status = {row["status"]: row["cnt"] for row in cursor.fetchall()}

        cursor.execute("SELECT pattern, COUNT(*) AS cnt FROM route_combinations GROUP BY pattern")
        combos_by_pattern = {row["pattern"]: row["cnt"] for row in cursor.fetchall()}

        cursor.execute("SELECT pricing_mode, COUNT(*) AS cnt FROM route_combinations GROUP BY pricing_mode")
        combos_by_pricing_mode = {row["pricing_mode"]: row["cnt"] for row in cursor.fetchall()}

        cursor.execute("SELECT COUNT(*) AS cnt FROM leg_price_observations")
        leg_observations = cursor.fetchone()["cnt"]

        cursor.execute("SELECT COUNT(*) AS cnt FROM roundtrip_price_observations")
        roundtrip_observations = cursor.fetchone()["cnt"]

        cursor.execute("SELECT COUNT(*) AS cnt FROM combination_price_observations")
        combination_observations = cursor.fetchone()["cnt"]

        return {
            "airports_total": airports_total,
            "origin_candidates": origin_candidates,
            "route_combinations_by_status": combos_by_status,
            "route_combinations_by_pattern": combos_by_pattern,
            "route_combinations_by_pricing_mode": combos_by_pricing_mode,
            "leg_price_observations": leg_observations,
            "roundtrip_price_observations": roundtrip_observations,
            "combination_observations": combination_observations,
        }

    # --------------------------------------------------------------------------
    # Dashboard & REST API Read Queries
    # --------------------------------------------------------------------------

    EXPORTABLE_TABLES = (
        "airports",
        "leg_price_observations",
        "roundtrip_price_observations",
        "route_combinations",
        "combination_price_observations",
        "deals",
    )

    def query_deals_filtered(
        self,
        max_price: Optional[float] = None,
        origin: Optional[str] = None,
        return_airport: Optional[str] = None,
        stopover_hub: Optional[str] = None,
        pattern: Optional[str] = None,
        pricing_mode: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Query persisted deals with optional filters, returning enriched dicts including parsed legs & deep links."""
        clauses: List[str] = []
        params: List[Any] = []

        if max_price is not None:
            clauses.append("total_price <= ?")
            params.append(float(max_price))
        if origin:
            clauses.append("origin = ?")
            params.append(origin.strip().upper())
        if return_airport:
            clauses.append("return_airport = ?")
            params.append(return_airport.strip().upper())
        if stopover_hub is not None and stopover_hub != "":
            if stopover_hub.strip().upper() == "NONE":
                clauses.append("stopover_hub = ''")
            else:
                clauses.append("stopover_hub = ?")
                params.append(stopover_hub.strip().upper())
        if pattern:
            clauses.append("pattern = ?")
            params.append(pattern.strip().upper())

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        # Fetch extra rows if pricing_mode filter is requested (stored inside raw_json)
        fetch_limit = max(1, min(limit, 500))
        sql_limit = fetch_limit * 4 if pricing_mode else fetch_limit
        sql_offset = 0 if pricing_mode else max(0, offset)

        cursor = self._conn.cursor()
        cursor.execute(
            f"SELECT * FROM deals {where_sql} ORDER BY total_price ASC LIMIT ? OFFSET ?",
            (*params, sql_limit, sql_offset),
        )
        rows = cursor.fetchall()

        results: List[Dict[str, Any]] = []
        target_mode = pricing_mode.strip().upper() if pricing_mode else None

        for row in rows:
            item = dict(row)
            raw_parsed: Dict[str, Any] = {}
            try:
                raw_parsed = json.loads(item.get("raw_json") or "{}")
            except Exception:
                raw_parsed = {}

            mode = raw_parsed.get("pricing_mode", "ONE_WAY_SUM")
            if target_mode and mode.upper() != target_mode:
                continue

            item["pricing_mode"] = mode
            item["one_way_total_price"] = raw_parsed.get("one_way_total_price")
            item["roundtrip_outer_price"] = raw_parsed.get("roundtrip_outer_price")
            item["multi_city_price"] = raw_parsed.get("multi_city_price")
            item["second_stopover_hub"] = raw_parsed.get("second_stopover_hub", "")
            item["second_stopover_days"] = raw_parsed.get("second_stopover_days", 0)
            item["legs"] = raw_parsed.get("legs", [])
            item["deep_links"] = raw_parsed.get("deep_links", {})
            item.pop("raw_json", None)
            results.append(item)

        if target_mode:
            return results[max(0, offset):max(0, offset) + fetch_limit]
        return results[:fetch_limit]

    def get_pattern_price_comparison(self) -> List[Dict[str, Any]]:
        """Query the v_pattern_price_comparison analytical view."""
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM v_pattern_price_comparison ORDER BY min_total_price ASC")
        return [dict(r) for r in cursor.fetchall()]

    def get_stopover_hub_analytics(self) -> List[Dict[str, Any]]:
        """Query the v_stopover_hub_analytics geo-joined analytical view."""
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM v_stopover_hub_analytics ORDER BY min_total_price ASC")
        return [dict(r) for r in cursor.fetchall()]

    def get_price_by_outbound_date(self, pattern: Optional[str] = None) -> List[Dict[str, Any]]:
        """Aggregate minimum & average combination prices per outbound departure date."""
        cursor = self._conn.cursor()
        if pattern:
            cursor.execute("""
                SELECT
                    outbound_date,
                    COUNT(*) AS evaluated_count,
                    SUM(CASE WHEN status = 'VALID_DEAL' THEN 1 ELSE 0 END) AS valid_deals,
                    MIN(total_price) AS min_price,
                    ROUND(AVG(total_price), 2) AS avg_price
                FROM route_combinations
                WHERE pattern = ? AND total_price IS NOT NULL
                GROUP BY outbound_date
                ORDER BY outbound_date ASC
            """, (pattern.strip().upper(),))
        else:
            cursor.execute("""
                SELECT
                    outbound_date,
                    COUNT(*) AS evaluated_count,
                    SUM(CASE WHEN status = 'VALID_DEAL' THEN 1 ELSE 0 END) AS valid_deals,
                    MIN(total_price) AS min_price,
                    ROUND(AVG(total_price), 2) AS avg_price
                FROM route_combinations
                WHERE total_price IS NOT NULL
                GROUP BY outbound_date
                ORDER BY outbound_date ASC
            """)
        return [dict(r) for r in cursor.fetchall()]

    def get_recent_runs(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Return recent search execution runs ordered newest first."""
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM search_runs ORDER BY id DESC LIMIT ?", (max(1, min(limit, 50)),))
        return [dict(r) for r in cursor.fetchall()]

    def get_filter_options(self) -> Dict[str, List[str]]:
        """Return distinct available filter values from persisted deals and combinations."""
        cursor = self._conn.cursor()
        opts: Dict[str, List[str]] = {}
        for col, key in (
            ("origin", "origins"),
            ("return_airport", "returns"),
            ("stopover_hub", "hubs"),
            ("pattern", "patterns"),
        ):
            cursor.execute(f"SELECT DISTINCT {col} FROM deals WHERE {col} != '' ORDER BY {col} ASC")
            opts[key] = [row[0] for row in cursor.fetchall()]
        return opts

    def get_airport_catalog_grouped(self) -> Dict[str, List[Dict[str, Any]]]:
        """Return airports grouped into DACH origins, stopover hubs, and destination candidates."""
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT iata, name, city, country, region, is_origin_candidate, is_stopover_hub
            FROM airports
            ORDER BY country ASC, city ASC, iata ASC
        """)
        origins: List[Dict[str, Any]] = []
        hubs: List[Dict[str, Any]] = []
        destinations: List[Dict[str, Any]] = []
        for row in cursor.fetchall():
            rec = dict(row)
            if rec["is_origin_candidate"]:
                origins.append(rec)
            else:
                destinations.append(rec)
            if rec["is_stopover_hub"]:
                hubs.append(rec)
        return {
            "origins": origins,
            "hubs": hubs,
            "destinations": destinations,
        }

    def get_cache_stats(self) -> Dict[str, int]:
        """Return count of active (non-expired) reusable cached legs and round-trip fares."""
        now_iso = datetime.now().isoformat()
        cursor = self._conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM search_cache WHERE expires_at > ? AND cache_key LIKE 'leg:%'",
            (now_iso,),
        )
        cached_legs = cursor.fetchone()["cnt"]
        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM search_cache WHERE expires_at > ? AND cache_key LIKE 'rt:%'",
            (now_iso,),
        )
        cached_roundtrips = cursor.fetchone()["cnt"]
        return {
            "cached_legs": cached_legs,
            "cached_roundtrips": cached_roundtrips,
            "cached_total": cached_legs + cached_roundtrips,
        }

    def iter_table_chunks(self, table_name: str, chunk_size: int = 2000):
        """Yield (column_names, rows_batch) chunks for O(chunk_size) streaming HTTP/file exports."""
        if table_name not in self.EXPORTABLE_TABLES:
            raise ValueError(f"Unsupported table '{table_name}'. Allowed: {self.EXPORTABLE_TABLES}")
        cursor = self._conn.cursor()
        cursor.execute(f"SELECT * FROM {table_name}")
        col_names = [desc[0] for desc in cursor.description]
        while True:
            batch = cursor.fetchmany(chunk_size)
            if not batch:
                break
            yield col_names, batch
