"""
SQLite Database manager for caching, deal persistence, and notification tracking.
"""

from datetime import datetime, timedelta
import json
import logging
import sqlite3
from typing import List, Optional, Tuple, Dict, Any

from database.models import Itinerary

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, db_path: str = "flights.db"):
        self.db_path = db_path
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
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

        # Performance tuning for SQLite
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA synchronous = NORMAL")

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

        # Indices
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_deals_price ON deals(total_price)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_deals_outbound ON deals(outbound_date)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_cache_expires ON search_cache(expires_at)")

        self._conn.commit()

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

    def set_cached_search(self, cache_key: str, data: Any, ttl_hours: int = 12) -> None:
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
        self._conn.commit()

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
