"""
Zero-dependency HTTP server providing the FlightSearch Web Dashboard & Big-Data Analytics REST API.
Sits cleanly on top of Database and SearchEngine without adding external web framework dependencies.
"""

import csv
from dataclasses import replace
from datetime import date, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import logging
import mimetypes
import os
import threading
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from config import config, SearchConfig
from database.airport_catalog import DACH_ORIGIN_AIRPORTS
from database.airport_names import get_airport_name
from database.db import Database
from engine.search_engine import SearchEngine

logger = logging.getLogger(__name__)

STATIC_DIR = os.path.realpath(os.path.join(os.path.dirname(__file__), "static"))


class DashboardState:
    """Shared state for the dashboard server (database access + background search status)."""

    def __init__(self, cfg: SearchConfig, db: Database):
        self.cfg = cfg
        self.db = db
        self.db_lock = threading.RLock()
        self.run_lock = threading.Lock()
        self.search_status: Dict[str, Any] = {
            "running": False,
            "started_at": None,
            "finished_at": None,
            "provider": cfg.flight_provider,
            "last_deals_found": None,
            "last_error": None,
        }

    @staticmethod
    def _normalize_iata_list(raw: Any, allow_all_dach: bool = False) -> List[str]:
        if raw is None:
            return []
        if isinstance(raw, str):
            tokens = [t.strip().upper() for t in raw.split(",") if t.strip()]
        elif isinstance(raw, list):
            tokens = [str(t).strip().upper() for t in raw if str(t).strip()]
        else:
            return []
        result: List[str] = []
        for token in tokens:
            if allow_all_dach and token == "ALL_DACH":
                for code in DACH_ORIGIN_AIRPORTS:
                    if code not in result:
                        result.append(code)
            elif len(token) == 3 and token.isalpha() and token not in result:
                result.append(token)
        return result

    def start_background_search(self, params: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
        """Launch a non-blocking dry-run search in a background thread using the shared reusable SQLite cache."""
        body = params or {}
        with self.run_lock:
            if self.search_status["running"]:
                return False, "Es läuft bereits ein Suchlauf."
            selected_provider = str(body.get("provider") or self.cfg.flight_provider or "mock").strip().lower()
            if selected_provider not in ("mock", "direct", "serpapi", "tequila"):
                return False, f"Unbekannter Provider '{selected_provider}'."

            origins = self._normalize_iata_list(body.get("origins"), allow_all_dach=True)
            if not origins:
                origins = list(self.cfg.origin_airports)

            allow_different_return = body.get("allow_different_return", True)
            returns = self._normalize_iata_list(body.get("returns"), allow_all_dach=True)
            max_return_cap = 0 if allow_different_return else 1

            destinations = self._normalize_iata_list(body.get("destinations"))
            if not destinations:
                destinations = list(self.cfg.destination_airports)

            stopover_mode = str(body.get("stopover_mode") or ("auto" if self.cfg.auto_nearby_stopover_hubs else "custom")).lower()
            auto_nearby = stopover_mode == "auto"
            stopover_hubs = self._normalize_iata_list(body.get("stopover_hubs"))
            if not auto_nearby and not stopover_hubs:
                stopover_hubs = list(self.cfg.allowed_stopover_hubs)

            try:
                out_start = (
                    date.fromisoformat(body["outbound_start_date"])
                    if body.get("outbound_start_date")
                    else self.cfg.outbound_start_date
                )
                out_end = (
                    date.fromisoformat(body["outbound_end_date"])
                    if body.get("outbound_end_date")
                    else self.cfg.outbound_end_date
                )
                latest_ret = (
                    date.fromisoformat(body["latest_return_arrival_date"])
                    if body.get("latest_return_arrival_date")
                    else self.cfg.latest_return_arrival_date
                )
            except ValueError as exc:
                return False, f"Ungültiges Datumsformat: {exc}"

            if out_start > out_end:
                return False, "Startdatum muss vor oder gleich dem Enddatum liegen."

            min_stay = max(1, int(body.get("min_stay_days") or self.cfg.min_vietnam_days))
            max_stay = max(min_stay, int(body.get("max_stay_days") or self.cfg.max_vietnam_days))
            min_stop = max(1, int(body.get("min_stopover_days") or self.cfg.min_stopover_days))
            max_stop = max(min_stop, int(body.get("max_stopover_days") or self.cfg.max_stopover_days))
            max_price = max(50.0, float(body.get("max_price_eur") or self.cfg.max_price_eur))
            radius_km = max(300.0, float(body.get("stopover_radius_km") or self.cfg.stopover_max_distance_km))
            step_days = max(1, int(body.get("step_days") or self.cfg.departure_step_days))
            no_cache = bool(body.get("no_cache", False))

            run_cfg = replace(
                self.cfg,
                flight_provider=selected_provider,
                origin_airports=origins,
                return_airports=returns,
                destination_airports=destinations,
                allowed_stopover_hubs=stopover_hubs,
                auto_nearby_stopover_hubs=auto_nearby,
                stopover_max_distance_km=radius_km,
                require_destination_open_jaw=bool(
                    body.get("require_open_jaw", self.cfg.require_destination_open_jaw)
                ),
                max_return_airports_per_origin=max_return_cap,
                outbound_start_date=out_start,
                outbound_end_date=out_end,
                latest_return_arrival_date=latest_ret,
                min_vietnam_days=min_stay,
                max_vietnam_days=max_stay,
                min_stopover_days=min_stop,
                max_stopover_days=max_stop,
                max_price_eur=max_price,
                departure_step_days=step_days,
                include_no_stopover=bool(body.get("include_no_stopover", self.cfg.include_no_stopover)),
                include_hub_roundtrip=bool(body.get("include_hub_roundtrip", self.cfg.include_hub_roundtrip)),
                include_double_stopover=bool(body.get("include_double_stopover", self.cfg.include_double_stopover)),
                enable_multi_city_pricing=bool(
                    body.get("enable_multi_city_pricing", self.cfg.enable_multi_city_pricing)
                ),
            )

            self.search_status.update({
                "running": True,
                "started_at": datetime.now().isoformat(),
                "finished_at": None,
                "provider": selected_provider,
                "active_route": f"{','.join(origins[:5])}{'…' if len(origins) > 5 else ''} → {','.join(destinations)}",
                "last_error": None,
            })

        def _worker() -> None:
            worker_db: Optional[Database] = None
            try:
                worker_db = Database(
                    run_cfg.sqlite_db_path,
                    cache_size_mb=run_cfg.sqlite_cache_size_mb,
                    mmap_size_mb=run_cfg.sqlite_mmap_size_mb,
                )
                engine = SearchEngine(cfg=run_cfg, db=worker_db, no_cache=no_cache)
                deals, _ = engine.execute_search(max_deals=50)
                with self.run_lock:
                    self.search_status.update({
                        "running": False,
                        "finished_at": datetime.now().isoformat(),
                        "last_deals_found": len(deals),
                        "last_error": None,
                    })
            except Exception as exc:
                logger.exception(f"Background search failed: {exc}")
                with self.run_lock:
                    self.search_status.update({
                        "running": False,
                        "finished_at": datetime.now().isoformat(),
                        "last_error": str(exc),
                    })
            finally:
                if worker_db is not None:
                    worker_db.close()

        thread = threading.Thread(target=_worker, name="flightsearch-web-run", daemon=True)
        thread.start()
        return (
            True,
            f"Suchlauf gestartet ({len(origins)} Abflughäfen → {','.join(destinations)}, Provider: {selected_provider}).",
        )


class FlightDashboardHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: Tuple[str, int], handler_cls, state: DashboardState):
        super().__init__(server_address, handler_cls)
        self.state = state


class FlightDashboardHandler(BaseHTTPRequestHandler):
    server: FlightDashboardHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("HTTP %s - %s", self.address_string(), format % args)

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_static_file(self, rel_path: str) -> None:
        safe_path = os.path.realpath(os.path.join(STATIC_DIR, rel_path.lstrip("/")))
        if not safe_path.startswith(STATIC_DIR + os.sep) and safe_path != STATIC_DIR:
            self._send_json({"error": "Forbidden"}, status=HTTPStatus.FORBIDDEN)
            return
        if not os.path.isfile(safe_path):
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        content_type, _ = mimetypes.guess_type(safe_path)
        if not content_type:
            content_type = "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type = f"{content_type}; charset=utf-8"

        with open(safe_path, "rb") as f:
            data = f.read()

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    @staticmethod
    def _first_param(qs: Dict[str, list], key: str, default: Optional[str] = None) -> Optional[str]:
        vals = qs.get(key)
        if not vals:
            return default
        val = vals[0].strip()
        return val if val != "" else default

    def _handle_config(self) -> None:
        state = self.server.state
        with state.db_lock:
            catalog = state.db.get_airport_catalog_grouped()
            cache_stats = state.db.get_cache_stats()

        cfg = state.cfg
        self._send_json({
            "catalog": catalog,
            "cache_stats": cache_stats,
            "defaults": {
                "provider": cfg.flight_provider,
                "origins": cfg.origin_airports,
                "returns": cfg.return_airports,
                "destinations": cfg.destination_airports,
                "require_open_jaw": cfg.require_destination_open_jaw,
                "allow_different_return": cfg.max_return_airports_per_origin == 0,
                "stopover_mode": "auto" if cfg.auto_nearby_stopover_hubs else "custom",
                "stopover_hubs": cfg.allowed_stopover_hubs,
                "stopover_radius_km": cfg.stopover_max_distance_km,
                "outbound_start_date": cfg.outbound_start_date.isoformat(),
                "outbound_end_date": cfg.outbound_end_date.isoformat(),
                "latest_return_arrival_date": cfg.latest_return_arrival_date.isoformat(),
                "min_stay_days": cfg.min_vietnam_days,
                "max_stay_days": cfg.max_vietnam_days,
                "min_stopover_days": cfg.min_stopover_days,
                "max_stopover_days": cfg.max_stopover_days,
                "max_price_eur": cfg.max_price_eur,
                "step_days": cfg.departure_step_days,
                "include_no_stopover": cfg.include_no_stopover,
                "include_hub_roundtrip": cfg.include_hub_roundtrip,
                "include_double_stopover": cfg.include_double_stopover,
                "enable_multi_city_pricing": cfg.enable_multi_city_pricing,
            },
        })

    def _handle_summary(self) -> None:
        state = self.server.state
        with state.db_lock:
            analytics = state.db.get_analytics_summary()
            cache_stats = state.db.get_cache_stats()
            best_deals = state.db.get_best_deals(max_price=999999.0, limit=1)
            top_deals = state.db.query_deals_filtered(max_price=state.cfg.top_deal_price_eur, limit=500)
            all_deals = state.db.query_deals_filtered(max_price=state.cfg.max_price_eur, limit=500)
            recent_runs = state.db.get_recent_runs(limit=5)
            filter_options = state.db.get_filter_options()

        with state.run_lock:
            search_status = dict(state.search_status)

        total_evaluated = sum(analytics["route_combinations_by_status"].values())
        cheapest_price = best_deals[0]["total_price"] if best_deals else None

        self._send_json({
            "kpis": {
                "cheapest_price": cheapest_price,
                "top_deals_count": len(top_deals),
                "valid_deals_count": len(all_deals),
                "total_combinations_evaluated": total_evaluated,
                "leg_price_observations": analytics["leg_price_observations"],
                "roundtrip_price_observations": analytics["roundtrip_price_observations"],
                "combination_observations": analytics["combination_observations"],
                "airports_total": analytics["airports_total"],
                "cached_legs": cache_stats["cached_legs"],
                "cached_roundtrips": cache_stats["cached_roundtrips"],
                "cached_total": cache_stats["cached_total"],
                "max_price_eur": state.cfg.max_price_eur,
                "top_deal_price_eur": state.cfg.top_deal_price_eur,
            },
            "analytics": analytics,
            "cache_stats": cache_stats,
            "filter_options": filter_options,
            "recent_runs": recent_runs,
            "search_status": search_status,
            "exportable_tables": list(Database.EXPORTABLE_TABLES),
        })

    def _handle_deals(self, qs: Dict[str, list]) -> None:
        state = self.server.state
        max_price_str = self._first_param(qs, "max_price")
        max_price = float(max_price_str) if max_price_str is not None else None
        limit = int(self._first_param(qs, "limit", "100") or "100")
        offset = int(self._first_param(qs, "offset", "0") or "0")

        with state.db_lock:
            deals = state.db.query_deals_filtered(
                max_price=max_price,
                origin=self._first_param(qs, "origin"),
                return_airport=self._first_param(qs, "return_airport"),
                stopover_hub=self._first_param(qs, "stopover_hub"),
                pattern=self._first_param(qs, "pattern"),
                pricing_mode=self._first_param(qs, "pricing_mode"),
                limit=limit,
                offset=offset,
            )

        for d in deals:
            d["origin_name"] = get_airport_name(d["origin"])
            d["return_airport_name"] = get_airport_name(d["return_airport"])
            d["stopover_hub_name"] = get_airport_name(d["stopover_hub"]) if d["stopover_hub"] else "Ohne Stopover"
            d["second_stopover_hub_name"] = (
                get_airport_name(d["second_stopover_hub"]) if d.get("second_stopover_hub") else ""
            )
            d["vietnam_entry_name"] = get_airport_name(d["vietnam_entry"])
            d["vietnam_exit_name"] = get_airport_name(d["vietnam_exit"])

        self._send_json({"count": len(deals), "deals": deals})

    def _handle_export(self, qs: Dict[str, list]) -> None:
        table = self._first_param(qs, "table", "route_combinations") or "route_combinations"
        fmt = (self._first_param(qs, "format", "jsonl") or "jsonl").lower()

        if table not in Database.EXPORTABLE_TABLES:
            self._send_json(
                {"error": f"Invalid table '{table}'", "allowed": list(Database.EXPORTABLE_TABLES)},
                status=HTTPStatus.BAD_REQUEST,
            )
            return
        if fmt not in ("jsonl", "csv"):
            self._send_json({"error": "Format must be 'jsonl' or 'csv'"}, status=HTTPStatus.BAD_REQUEST)
            return

        content_type = "application/x-ndjson; charset=utf-8" if fmt == "jsonl" else "text/csv; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{table}.{fmt}"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        state = self.server.state
        with state.db_lock:
            wrote_header = False
            for col_names, batch in state.db.iter_table_chunks(table, chunk_size=2000):
                if fmt == "csv":
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    if not wrote_header:
                        writer.writerow(col_names)
                        wrote_header = True
                    for row in batch:
                        writer.writerow([row[col] for col in col_names])
                    self.wfile.write(buf.getvalue().encode("utf-8"))
                else:
                    lines = [
                        json.dumps({col: row[col] for col in col_names}, ensure_ascii=False)
                        for row in batch
                    ]
                    self.wfile.write(("\n".join(lines) + "\n").encode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            self._send_static_file("index.html")
            return
        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return
        if path.startswith("/static/"):
            self._send_static_file(path[len("/static/"):])
            return

        try:
            if path == "/api/config":
                self._handle_config()
            elif path == "/api/summary":
                self._handle_summary()
            elif path == "/api/deals":
                self._handle_deals(qs)
            elif path == "/api/analytics/patterns":
                with self.server.state.db_lock:
                    rows = self.server.state.db.get_pattern_price_comparison()
                self._send_json({"patterns": rows})
            elif path == "/api/analytics/hubs":
                with self.server.state.db_lock:
                    rows = self.server.state.db.get_stopover_hub_analytics()
                self._send_json({"hubs": rows})
            elif path == "/api/analytics/price-trend":
                pattern = self._first_param(qs, "pattern")
                with self.server.state.db_lock:
                    rows = self.server.state.db.get_price_by_outbound_date(pattern=pattern)
                self._send_json({"series": rows})
            elif path == "/api/search/status":
                with self.server.state.run_lock:
                    status = dict(self.server.state.search_status)
                self._send_json(status)
            elif path == "/api/export":
                self._handle_export(qs)
            else:
                self._send_json({"error": "Endpoint not found"}, status=HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            logger.exception(f"Unhandled error in GET {path}: {exc}")
            self._send_json({"error": "Internal server error"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/search/run":
            self._send_json({"error": "Endpoint not found"}, status=HTTPStatus.NOT_FOUND)
            return

        content_len = int(self.headers.get("Content-Length", "0") or "0")
        body_data: Dict[str, Any] = {}
        if content_len > 0:
            raw = self.rfile.read(min(content_len, 65536))
            try:
                body_data = json.loads(raw.decode("utf-8"))
            except Exception:
                self._send_json({"error": "Invalid JSON body"}, status=HTTPStatus.BAD_REQUEST)
                return

        started, msg = self.server.state.start_background_search(body_data)
        status = HTTPStatus.ACCEPTED if started else HTTPStatus.CONFLICT
        self._send_json({"started": started, "message": msg}, status=status)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    cfg: SearchConfig = config,
    db: Optional[Database] = None,
) -> FlightDashboardHTTPServer:
    """Create a configured FlightDashboardHTTPServer instance (useful for both CLI and unit tests)."""
    active_db = db or Database(
        cfg.sqlite_db_path,
        cache_size_mb=cfg.sqlite_cache_size_mb,
        mmap_size_mb=cfg.sqlite_mmap_size_mb,
    )
    state = DashboardState(cfg=cfg, db=active_db)
    return FlightDashboardHTTPServer((host, port), FlightDashboardHandler, state)


def run_dashboard_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    cfg: SearchConfig = config,
    db: Optional[Database] = None,
) -> None:
    """Start the blocking multi-threaded dashboard server until interrupted."""
    server = create_server(host=host, port=port, cfg=cfg, db=db)
    logger.info(f"FlightSearch Web Dashboard listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down FlightSearch Web Dashboard...")
    finally:
        server.server_close()
