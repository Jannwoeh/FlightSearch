#!/usr/bin/env python3
"""
FlightSearch: Automated Multi-City & Open-Jaw Flight Search Pipeline
South Germany -> Vietnam (HAN <-> SGN) + Asian Stopover (August/September 2027)
"""

import argparse
from datetime import datetime
import json
import logging
import os
import sys
from typing import Optional

from config import config, SearchConfig
from database.airport_catalog import DACH_ORIGIN_AIRPORTS
from database.db import Database
from database.models import Itinerary, FlightLeg, FlightSegment
from database.airport_names import get_airport_name
from engine.search_engine import SearchEngine
from notifier.email_builder import build_email_content
from notifier.mailer import FlightMailer
from providers.factory import get_flight_provider


def setup_logging(log_level: str = "INFO") -> None:
    numeric_level = getattr(logging.LogLevel if hasattr(logging, "LogLevel") else logging, log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def show_database_status(db: Database, cfg: Optional[SearchConfig] = None) -> None:
    """Print saved deals from SQLite with full details: city names, times, airlines, durations, and booking links."""
    active_cfg = cfg or config
    all_deals = db.get_best_deals(max_price=active_cfg.max_price_eur, limit=100)
    # Filter to matching origin & return airports
    deals = [
        d for d in all_deals
        if d['origin'] in active_cfg.origin_airports
        and d['return_airport'] in active_cfg.effective_return_airports
    ][:10]

    print("\n" + "=" * 80)
    print(f"✈️ TOP-FLUGANGEBOTE AUS DER DATENBANK (Zielbudget: <= {active_cfg.max_price_eur:.2f} €):")
    print(f"   Flughäfen: {', '.join(active_cfg.origin_airports)}")
    print("=" * 80)
    if not deals:
        print("Bisher keine passenden Flugangebote für diese Flughäfen in der Datenbank gefunden.")
        return

    for idx, d in enumerate(deals, start=1):
        orig_name = get_airport_name(d['origin'])
        ret_name = get_airport_name(d['return_airport'])
        hub_name = get_airport_name(d['stopover_hub']) if d['stopover_hub'] else "Ohne Stopover"
        vn_entry = get_airport_name(d['vietnam_entry'])
        vn_exit = get_airport_name(d['vietnam_exit'])

        badge = "🟢 [TOP-DEAL <= 750€]" if d['total_price'] <= 750.0 else "🔵 [DEAL <= 800€]"
        openjaw = f" (Gabelflug Rückkehr nach {ret_name})" if d['origin'] != d['return_airport'] else ""

        print(f"\n#{idx:02d} {badge} GESAMTPREIS: {d['total_price']:.2f} € pro Person{openjaw} [{d['pattern']}]")
        if d['stopover_hub']:
            print(f"    Reiseroute: {orig_name} -> {hub_name} ({d['stopover_days']} Tage) -> Ziel ({vn_entry} -> {vn_exit}, {d['vietnam_days']} Tage) -> {ret_name}")
        else:
            print(f"    Reiseroute: {orig_name} -> Ziel ({vn_entry} -> {vn_exit}, {d['vietnam_days']} Tage, ohne Stopover) -> {ret_name}")
        print(f"    Reisedaten: {d['outbound_date']} bis {d['return_arrival_date']}")

        # Parse raw legs if available
        try:
            raw = json.loads(d['raw_json'])
            legs = raw.get('legs', [])
            print("    Flugdetails:")
            for leg_idx, leg in enumerate(legs, start=1):
                airlines = ", ".join(leg.get('airlines', []))
                dep_time = leg.get('departure_time', '')
                arr_time = leg.get('arrival_time', '')
                dep_t = dep_time.split('T')[1][:5] + " Uhr" if 'T' in dep_time else dep_time
                arr_t = arr_time.split('T')[1][:5] + " Uhr" if 'T' in arr_time else arr_time
                l_orig = get_airport_name(leg.get('origin', ''))
                l_dest = get_airport_name(leg.get('destination', ''))
                print(f"      Leg {leg_idx}: {leg.get('departure_date')} | {l_orig} -> {l_dest}")
                print(f"             Airline: {airlines} | Abflug: {dep_t} - Ankunft: {arr_t}")
            deep_links = raw.get('deep_links', {})
            if deep_links.get('google_flights'):
                print(f"    🛒 Wo buchen (Google Flights): {deep_links['google_flights']}")
        except Exception:
            pass
        print("-" * 80)
    print("=" * 80 + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Automated Multi-City & Open-Jaw Flight Search (South Germany -> Vietnam + Asia Stopover, Aug 2027)"
    )
    parser.add_argument(
        "--provider",
        choices=["mock", "serpapi", "tequila", "direct"],
        default=None,
        help="Flight search provider override: direct (keyless Google Flights), serpapi, tequila, mock",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Execute search and generate report without sending live emails",
    )
    parser.add_argument(
        "--force-email",
        action="store_true",
        help="Always send email with current top deals regardless of whether they were notified before",
    )
    parser.add_argument(
        "--step-days",
        type=int,
        default=None,
        help="Departure stride in days (e.g. 3 = sample departures every 3rd day in August)",
    )
    parser.add_argument(
        "--max-deals",
        type=int,
        default=25,
        help="Maximum number of top deals to display and include in email",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Show current database deals and exit",
    )
    parser.add_argument(
        "--export-html",
        type=str,
        default=None,
        help="Save generated HTML email to specified file (e.g. report.html)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass local cache and query live flights directly from provider",
    )
    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear search cache table in SQLite and exit",
    )
    parser.add_argument(
        "--origins",
        type=str,
        default=None,
        help="Comma-separated origin airports or 'ALL_DACH' (all DE + BSL,SZG,VIE,ZRH)",
    )
    parser.add_argument(
        "--destinations",
        type=str,
        default=None,
        help="Comma-separated list of destination airports to use (e.g. --destinations HAN,SGN or --destinations NRT,KIX,FUK)",
    )
    parser.add_argument(
        "--auto-stopovers",
        action="store_true",
        help="Automatically select stopover hubs geographically close to configured destination(s)",
    )
    parser.add_argument(
        "--stopover-radius-km",
        type=float,
        default=None,
        help="Maximum distance in km from destination(s) when using --auto-stopovers (default: 3000)",
    )
    parser.add_argument(
        "--exclude-airports",
        "--exclude",
        dest="exclude_airports",
        type=str,
        default=None,
        help="Comma-separated list of airports to exclude (e.g. --exclude VIE or --exclude VIE,SZG)",
    )
    parser.add_argument(
        "--double-stopover",
        action="store_true",
        help="Enable 4-leg DOUBLE_STOPOVER combinations (stopovers on both outbound and inbound)",
    )
    parser.add_argument(
        "--multi-city-pricing",
        action="store_true",
        help="Also query combined multi-city through-fares for top candidate deals",
    )
    parser.add_argument(
        "--no-benchmark",
        action="store_true",
        help="Skip 2-leg NO_STOPOVER benchmark combinations",
    )
    parser.add_argument(
        "--export-analytics",
        type=str,
        default=None,
        help="Stream-export Big-Data SQLite analytics tables to the specified directory (NDJSON/CSV)",
    )
    parser.add_argument(
        "--export-format",
        choices=["jsonl", "csv"],
        default="jsonl",
        help="Format for --export-analytics (default: jsonl)",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Start the zero-dependency Web Dashboard & Big-Data Analytics UI",
    )
    parser.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        help="Bind host for --serve (default: 127.0.0.1; use 0.0.0.0 on a remote VM)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8080,
        help="Bind port for --serve (default: 8080)",
    )
    parser.add_argument(
        "--log-level",
        default=config.log_level,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )

    args = parser.parse_args()
    setup_logging(args.log_level)
    logger = logging.getLogger("flight_search")

    cfg = config
    if args.provider:
        cfg.flight_provider = args.provider
    if args.step_days:
        cfg.departure_step_days = args.step_days
    if args.origins:
        parsed_origins = []
        for token in args.origins.split(","):
            code = token.strip().upper()
            if code == "ALL_DACH":
                for dach in DACH_ORIGIN_AIRPORTS:
                    if dach not in parsed_origins:
                        parsed_origins.append(dach)
            elif code and code not in parsed_origins:
                parsed_origins.append(code)
        cfg.origin_airports = parsed_origins
    if args.destinations:
        cfg.destination_airports = [a.strip().upper() for a in args.destinations.split(",") if a.strip()]
    if args.auto_stopovers:
        cfg.auto_nearby_stopover_hubs = True
    if args.stopover_radius_km is not None:
        cfg.stopover_max_distance_km = args.stopover_radius_km
    if args.exclude_airports:
        excluded = {a.strip().upper() for a in args.exclude_airports.split(",") if a.strip()}
        cfg.origin_airports = [a for a in cfg.origin_airports if a not in excluded]
        cfg.return_airports = [a for a in cfg.return_airports if a not in excluded]
        cfg.destination_airports = [a for a in cfg.destination_airports if a not in excluded]
        cfg.allowed_stopover_hubs = [h for h in cfg.allowed_stopover_hubs if h not in excluded]
    if args.double_stopover:
        cfg.include_double_stopover = True
    if args.multi_city_pricing:
        cfg.enable_multi_city_pricing = True
    if args.no_benchmark:
        cfg.include_no_stopover = False

    db = Database(cfg.sqlite_db_path)

    if args.clear_cache:
        deleted = db.clear_cache()
        logger.info(f"Search cache successfully cleared ({deleted} entries removed).")
        return 0

    if args.serve:
        from web.server import run_dashboard_server

        run_dashboard_server(host=args.host, port=args.port, cfg=cfg, db=db)
        return 0

    if args.status:
        show_database_status(db, cfg)
        if args.export_analytics:
            counts = db.export_analytics(args.export_analytics, fmt=args.export_format)
            logger.info(f"Exported analytics tables ({args.export_format}) to {args.export_analytics}: {counts}")
        return 0

    logger.info("Initializing Flight Search Pipeline...")
    logger.info(
        f"Origins: {', '.join(cfg.origin_airports)} | "
        f"Returns: {', '.join(cfg.effective_return_airports)}"
    )
    if args.exclude_airports:
        logger.info(f"Excluded airports: {args.exclude_airports.upper()}")
    logger.info(
        f"Destinations: {', '.join(cfg.destination_airports)} | "
        f"Stopovers: {', '.join(cfg.effective_stopover_hubs)}"
    )
    logger.info(f"Budget: Top Deals <= {cfg.top_deal_price_eur:.0f} EUR, Max <= {cfg.max_price_eur:.0f} EUR")
    logger.info(f"Provider: {cfg.flight_provider} | Stride: {cfg.departure_step_days} days | Workers: {cfg.max_parallel_workers}")
    if args.no_cache:
        logger.info("Bypassing cache (--no-cache): Alle Flugstrecken werden live neu abgefragt! 🌐")

    engine = SearchEngine(cfg=cfg, db=db, no_cache=args.no_cache)
    all_deals, deals_to_notify = engine.execute_search(max_deals=args.max_deals)

    logger.info(f"Search complete. Total valid deals found: {len(all_deals)} (Deals to notify: {len(deals_to_notify)})")

    # Determine which deals to report (new/dropped or all top deals if forced/always)
    reporting_deals = all_deals if (args.force_email or cfg.always_send_email) else (deals_to_notify or all_deals)

    # Export HTML if requested
    if args.export_html and reporting_deals:
        subject, html_content, _ = build_email_content(reporting_deals)
        with open(args.export_html, "w", encoding="utf-8") as f:
            f.write(html_content)
        logger.info(f"HTML email preview saved to: {args.export_html}")

    # Handle Email dispatch
    mailer = FlightMailer(cfg)
    should_send = (
        bool(deals_to_notify)
        or args.force_email
        or cfg.always_send_email
        or (not all_deals and cfg.send_status_email_if_empty)
    )

    if should_send and reporting_deals:
        success = mailer.send_deals_notification(
            deals=reporting_deals,
            is_dry_run=args.dry_run,
        )
        if success:
            if deals_to_notify:
                db.mark_notified([d.signature for d in deals_to_notify])
                logger.info(f"Marked {len(deals_to_notify)} deals as notified in database.")
            else:
                logger.info("Top deals email sent successfully.")
    else:
        logger.info("No new deals or price drops detected since last run. No email dispatched.")

    # Export Big-Data analytics tables if requested
    if args.export_analytics:
        counts = db.export_analytics(args.export_analytics, fmt=args.export_format)
        logger.info(f"Exported analytics tables ({args.export_format}) to {args.export_analytics}: {counts}")

    # Show summary in terminal
    show_database_status(db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
