"""
Factory to instantiate flight search providers based on configuration.
"""

import logging
from config import config, SearchConfig
from providers.base import FlightProvider
from providers.mock_provider import MockFlightProvider
from providers.serpapi_flights import SerpApiFlightsProvider
from providers.kiwi_tequila import KiwiTequilaProvider
from providers.direct_google_flights import DirectGoogleFlightsProvider

logger = logging.getLogger(__name__)


def get_flight_provider(cfg: SearchConfig = config) -> FlightProvider:
    provider_name = cfg.flight_provider.lower().strip()

    pool_size = max(64, cfg.http_pool_size, cfg.max_parallel_workers)

    if provider_name in ("direct", "google", "keyless"):
        logger.info("Using DirectGoogleFlightsProvider (Keyless / No API Key required).")
        return DirectGoogleFlightsProvider(pool_size=pool_size)

    elif provider_name == "serpapi":
        if not cfg.serpapi_key:
            logger.warning("SERPAPI_KEY is not configured! Falling back to DirectGoogleFlightsProvider.")
            return DirectGoogleFlightsProvider(pool_size=pool_size)
        return SerpApiFlightsProvider(api_key=cfg.serpapi_key, pool_size=pool_size)

    elif provider_name == "tequila":
        if not cfg.tequila_api_key:
            logger.warning("TEQUILA_API_KEY is not configured! Falling back to MockFlightProvider.")
            return MockFlightProvider()
        return KiwiTequilaProvider(api_key=cfg.tequila_api_key, pool_size=pool_size)

    elif provider_name == "mock":
        return MockFlightProvider()

    else:
        logger.warning(f"Unknown flight provider '{provider_name}'. Defaulting to DirectGoogleFlightsProvider.")
        return DirectGoogleFlightsProvider(pool_size=pool_size)
