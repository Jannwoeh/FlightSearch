"""
Configuration module for FlightSearch pipeline.
Handles loading environment variables, settings, and constants.
"""

import os
from dataclasses import dataclass, field
from datetime import date
from typing import List, Set

from database.airport_catalog import DACH_ORIGIN_AIRPORTS, find_nearby_stopover_hubs


def load_env_file(filepath: str = ".env") -> None:
    """Lightweight .env loader that doesn't strictly depend on python-dotenv."""
    if not os.path.exists(filepath):
        return
    try:
        from dotenv import load_dotenv
        load_dotenv(filepath)
    except ImportError:
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip("'\"")
                if key and key not in os.environ:
                    os.environ[key] = val


# Load .env if present
load_env_file()


# ==============================================================================
# Hard Exclusion Rules (Middle East & Forbidden Stopovers)
# ==============================================================================

# Middle East Airport Codes (STRICTLY FORBIDDEN at any point / any layover)
MIDDLE_EAST_AIRPORTS: Set[str] = {
    # United Arab Emirates
    "DXB", "DWC", "AUH", "SHJ", "RKT", "FJR", "AAN",
    # Qatar
    "DOH",
    # Saudi Arabia
    "RUH", "JED", "DMM", "MED", "AHB", "ELQ", "GIZ", "TIF", "HAS",
    # Bahrain
    "BAH",
    # Kuwait
    "KWI",
    # Oman
    "MCT", "SLL", "OHS", "KHS",
    # Jordan
    "AMM", "AQJ",
    # Israel
    "TLV", "VDA", "ETH", "HFA",
    # Iraq
    "BGW", "BSR", "EBL", "NJF", "SDA",
    # Iran
    "IKA", "THR", "MHD", "SYZ", "TBZ", "IFN", "AWZ",
    # Lebanon & Syria & Yemen
    "BEY", "DAM", "ALP", "LTK", "SAH", "ADE", "RIY"
}

# Middle East Airline Codes (IATA) and Names (STRICTLY FORBIDDEN)
MIDDLE_EAST_AIRLINE_CODES: Set[str] = {
    "EK",  # Emirates
    "QR",  # Qatar Airways
    "EY",  # Etihad Airways
    "SV",  # Saudia
    "GF",  # Gulf Air
    "WY",  # Oman Air
    "FZ",  # Flydubai
    "G9",  # Air Arabia
    "RJ",  # Royal Jordanian
    "KU",  # Kuwait Airways
    "ME",  # Middle East Airlines
    "LY",  # El Al
    "XY",  # Flynas
    "J9",  # Jazeera Airways
    "OV",  # SalamAir
    "IR",  # Iran Air
    "W5",  # Mahan Air
    "IA",  # Iraqi Airways
}

MIDDLE_EAST_AIRLINE_NAMES: List[str] = [
    "emirates",
    "qatar",
    "etihad",
    "saudia",
    "saudi arabian",
    "gulf air",
    "oman air",
    "flydubai",
    "air arabia",
    "royal jordanian",
    "kuwait airways",
    "middle east airlines",
    "el al",
    "flynas",
    "jazeera",
    "salamair",
    "iran air",
    "mahan air",
    "iraqi airways",
]

# Forbidden 3-4 days stopover airports (CAN ONLY be transit <24h, never multi-day stopover)
FORBIDDEN_STOPOVER_AIRPORTS: Set[str] = {"BKK", "DMK"}

# Origins in South Germany and nearby (Major international airports with long-haul / feeder connections)
DEFAULT_ORIGINS: List[str] = ["FRA", "MUC", "STR", "VIE", "SZG"]

# Allowed 3-4 days Asian Stopover Hubs
DEFAULT_ALLOWED_STOPOVER_HUBS: List[str] = [
    "KUL", "SIN", "TPE", "PEK", "PKX", "PVG", "CAN", "SZX", "CTU", "CKG", "HKG"
]

# Default destination airports (Open-Jaw by default when >= 2 airports configured)
DEFAULT_DESTINATIONS: List[str] = ["HAN", "SGN"]

# Backward-compatible alias
VIETNAM_AIRPORTS: Set[str] = set(DEFAULT_DESTINATIONS)


def _parse_airport_list(
    env_key: str,
    default: List[str],
    apply_exclusions: bool = True,
) -> List[str]:
    """Parse a comma-separated IATA airport list from environment variables (supports 'ALL_DACH')."""
    raw = os.getenv(env_key)
    items = raw.split(",") if raw is not None else default
    excluded: Set[str] = set()
    if apply_exclusions:
        excluded = {
            x.strip().upper()
            for x in os.getenv("EXCLUDE_AIRPORTS", "").split(",")
            if x.strip()
        }
    result: List[str] = []
    for item in items:
        code = item.strip().upper()
        if code == "ALL_DACH":
            for dach_code in DACH_ORIGIN_AIRPORTS:
                if dach_code not in excluded and dach_code not in result:
                    result.append(dach_code)
            continue
        if code and code not in excluded and code not in result:
            result.append(code)
    return result


@dataclass
class SearchConfig:
    # Provider: 'mock', 'serpapi', 'tequila', 'direct'
    flight_provider: str = os.getenv("FLIGHT_PROVIDER", "mock").lower()

    # API Keys
    serpapi_key: str = os.getenv("SERPAPI_KEY", "")
    tequila_api_key: str = os.getenv("TEQUILA_API_KEY", "")

    # Pricing Limits
    max_price_eur: float = float(os.getenv("MAX_PRICE_EUR", "800.0"))
    top_deal_price_eur: float = float(os.getenv("TOP_DEAL_PRICE_EUR", "750.0"))

    # Dates
    outbound_start_date: date = date.fromisoformat(os.getenv("OUTBOUND_START_DATE", "2027-08-01"))
    outbound_end_date: date = date.fromisoformat(os.getenv("OUTBOUND_END_DATE", "2027-08-31"))
    latest_return_arrival_date: date = date.fromisoformat(
        os.getenv("LATEST_RETURN_ARRIVAL_DATE", "2027-08-29")
    )

    # Durations (days)
    min_vietnam_days: int = int(os.getenv("MIN_VIETNAM_DAYS", "12"))
    max_vietnam_days: int = int(os.getenv("MAX_VIETNAM_DAYS", "14"))
    min_stopover_days: int = int(os.getenv("MIN_STOPOVER_DAYS", "3"))
    max_stopover_days: int = int(os.getenv("MAX_STOPOVER_DAYS", "4"))

    # Airports (fully configurable, independent of specific airports or airport counts)
    origin_airports: List[str] = field(
        default_factory=lambda: _parse_airport_list("ORIGIN_AIRPORTS", DEFAULT_ORIGINS)
    )
    return_airports: List[str] = field(
        default_factory=lambda: _parse_airport_list("RETURN_AIRPORTS", [])
    )
    destination_airports: List[str] = field(
        default_factory=lambda: _parse_airport_list("DESTINATION_AIRPORTS", DEFAULT_DESTINATIONS)
    )
    allowed_stopover_hubs: List[str] = field(
        default_factory=lambda: _parse_airport_list("ALLOWED_STOPOVER_HUBS", DEFAULT_ALLOWED_STOPOVER_HUBS)
    )
    forbidden_stopover_airports: Set[str] = field(
        default_factory=lambda: set(
            _parse_airport_list(
                "FORBIDDEN_STOPOVER_AIRPORTS",
                sorted(FORBIDDEN_STOPOVER_AIRPORTS),
                apply_exclusions=False,
            )
        )
    )
    excluded_transit_airports: Set[str] = field(
        default_factory=lambda: set(MIDDLE_EAST_AIRPORTS)
    )
    excluded_airline_codes: Set[str] = field(
        default_factory=lambda: set(MIDDLE_EAST_AIRLINE_CODES)
    )
    excluded_airline_names: List[str] = field(
        default_factory=lambda: list(MIDDLE_EAST_AIRLINE_NAMES)
    )

    # Routing & Geo-Proximity Stopover options
    require_destination_open_jaw: bool = (
        os.getenv("REQUIRE_DESTINATION_OPEN_JAW", "true").lower() in ("true", "1", "yes")
    )
    # Optional cap on return airports tested per origin (0 = test all effective return airports)
    max_return_airports_per_origin: int = int(os.getenv("MAX_RETURN_AIRPORTS_PER_ORIGIN", "0"))
    # Automatically pick stopover hubs geographically close to configured destination(s)
    auto_nearby_stopover_hubs: bool = (
        os.getenv("AUTO_NEARBY_STOPOVER_HUBS", "false").lower() in ("true", "1", "yes")
    )
    stopover_max_distance_km: float = float(os.getenv("STOPOVER_MAX_DISTANCE_KM", "3000.0"))
    max_stopover_hubs: int = int(os.getenv("MAX_STOPOVER_HUBS", "10"))
    analytics_batch_size: int = int(os.getenv("ANALYTICS_BATCH_SIZE", "2000"))

    # Exhaustive route pattern & pricing options
    include_no_stopover: bool = (
        os.getenv("INCLUDE_NO_STOPOVER", "true").lower() in ("true", "1", "yes")
    )
    include_hub_roundtrip: bool = (
        os.getenv("INCLUDE_HUB_ROUNDTRIP", "true").lower() in ("true", "1", "yes")
    )
    include_double_stopover: bool = (
        os.getenv("INCLUDE_DOUBLE_STOPOVER", "false").lower() in ("true", "1", "yes")
    )
    enable_roundtrip_pricing: bool = (
        os.getenv("ENABLE_ROUNDTRIP_PRICING", "true").lower() in ("true", "1", "yes")
    )
    enable_multi_city_pricing: bool = (
        os.getenv("ENABLE_MULTI_CITY_PRICING", "false").lower() in ("true", "1", "yes")
    )
    multi_city_top_candidates: int = int(os.getenv("MULTI_CITY_TOP_CANDIDATES", "25"))
    max_leg_candidates_per_slice: int = int(os.getenv("MAX_LEG_CANDIDATES_PER_SLICE", "3"))
    record_all_combination_observations: bool = (
        os.getenv("RECORD_ALL_COMBINATION_OBSERVATIONS", "true").lower() in ("true", "1", "yes")
    )

    # Search planner step (1 = evaluate every departure day without skipping)
    departure_step_days: int = int(os.getenv("SEARCH_DEPARTURE_STEP_DAYS", "1"))

    # Database & SQLite performance tuning (optimized for multi-core Linux servers)
    sqlite_db_path: str = os.getenv("SQLITE_DB_PATH", "flights.db")
    sqlite_cache_size_mb: int = int(os.getenv("SQLITE_CACHE_SIZE_MB", "256"))
    sqlite_mmap_size_mb: int = int(os.getenv("SQLITE_MMAP_SIZE_MB", "1024"))

    # Logging
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    # Cache TTL in hours
    cache_ttl_hours: int = int(os.getenv("CACHE_TTL_HOURS", "24"))

    # Parallel workers for I/O-bound flight fetching (defaults to 8x CPU cores, capped at 48 by default, max 128)
    max_parallel_workers: int = int(
        os.getenv("MAX_PARALLEL_WORKERS", str(min(48, max(16, (os.cpu_count() or 4) * 8))))
    )
    http_pool_size: int = int(os.getenv("HTTP_POOL_SIZE", "128"))

    # Email notification settings
    always_send_email: bool = os.getenv("ALWAYS_SEND_EMAIL", "true").lower() in ("true", "1", "yes")

    # SMTP E-Mail configuration
    smtp_enabled: bool = os.getenv("SMTP_ENABLED", "false").lower() in ("true", "1", "yes")
    smtp_host: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_to: str = os.getenv("SMTP_TO", "")
    smtp_from: str = os.getenv("SMTP_FROM", os.getenv("SMTP_USER", ""))
    send_status_email_if_empty: bool = os.getenv("SEND_STATUS_EMAIL_IF_EMPTY", "true").lower() in (
        "true", "1", "yes"
    )

    @property
    def effective_return_airports(self) -> List[str]:
        """Return configured return airports, defaulting to origin_airports if empty."""
        return self.return_airports if self.return_airports else self.origin_airports

    @property
    def effective_stopover_hubs(self) -> List[str]:
        """
        Resolve active stopover hubs.
        When auto_nearby_stopover_hubs is enabled (or allowed_stopover_hubs is empty/'AUTO'),
        dynamically selects stopover hubs geographically near the configured destination(s).
        """
        use_auto = self.auto_nearby_stopover_hubs or (
            not self.allowed_stopover_hubs
            or [h.upper() for h in self.allowed_stopover_hubs] == ["AUTO"]
        )
        if use_auto:
            nearby = find_nearby_stopover_hubs(
                destinations=self.destination_airports,
                max_distance_km=self.stopover_max_distance_km,
                forbidden=self.forbidden_stopover_airports,
                limit=self.max_stopover_hubs if self.max_stopover_hubs > 0 else None,
            )
            if nearby:
                return nearby
        return [
            h.strip().upper()
            for h in self.allowed_stopover_hubs
            if h.strip()
            and h.strip().upper() != "AUTO"
            and h.strip().upper() not in self.forbidden_stopover_airports
        ]

    @property
    def destination_pairs(self) -> List[tuple[str, str]]:
        """
        Compute valid (entry, exit) destination pairs dynamically for any number
        of configured destination_airports (1 -> round-trip, >=2 -> open-jaw or all pairs).
        """
        dests = [d.strip().upper() for d in self.destination_airports if d.strip()]
        if not dests:
            return []
        if len(dests) == 1:
            return [(dests[0], dests[0])]
        if self.require_destination_open_jaw:
            return [(a, b) for a in dests for b in dests if a != b]
        return [(a, b) for a in dests for b in dests]


# Global default configuration instance
config = SearchConfig()
