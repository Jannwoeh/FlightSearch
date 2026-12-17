"""
Configuration module for FlightSearch pipeline.
Handles loading environment variables, settings, and constants.
"""

import os
from dataclasses import dataclass, field
from datetime import date
from typing import List, Set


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

# Vietnam Airports
VIETNAM_AIRPORTS: Set[str] = {"HAN", "SGN"}


@dataclass
class SearchConfig:
    # Provider: 'mock', 'serpapi', 'tequila'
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

    # Airports
    origin_airports: List[str] = field(
        default_factory=lambda: [
            a.strip().upper()
            for a in os.getenv("ORIGIN_AIRPORTS", ",".join(DEFAULT_ORIGINS)).split(",")
            if a.strip() and a.strip().upper() not in {
                x.strip().upper() for x in os.getenv("EXCLUDE_AIRPORTS", "").split(",") if x.strip()
            }
        ]
    )
    allowed_stopover_hubs: List[str] = field(
        default_factory=lambda: [
            h.strip().upper()
            for h in os.getenv(
                "ALLOWED_STOPOVER_HUBS", ",".join(DEFAULT_ALLOWED_STOPOVER_HUBS)
            ).split(",")
            if h.strip() and h.strip().upper() not in {
                x.strip().upper() for x in os.getenv("EXCLUDE_AIRPORTS", "").split(",") if x.strip()
            }
        ]
    )

    # Search planner step (days between sampled outbound departures to conserve API quota)
    departure_step_days: int = int(os.getenv("SEARCH_DEPARTURE_STEP_DAYS", "3"))

    # Database
    sqlite_db_path: str = os.getenv("SQLITE_DB_PATH", "flights.db")

    # Logging
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    # Cache TTL in hours
    cache_ttl_hours: int = int(os.getenv("CACHE_TTL_HOURS", "24"))

    # Parallel workers for fetching flights
    max_parallel_workers: int = int(os.getenv("MAX_PARALLEL_WORKERS", "8"))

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


# Global default configuration instance
config = SearchConfig()
