"""
Airport and Airline name helpers for human-readable display.
"""

from typing import Dict

AIRPORT_CITY_NAMES: Dict[str, str] = {
    # Germany & Surroundings
    "STR": "Stuttgart",
    "MUC": "München",
    "FRA": "Frankfurt am Main",
    "VIE": "Wien",
    "SZG": "Salzburg",
    "FMM": "Memmingen (Allgäu)",
    # Vietnam
    "HAN": "Hanoi (Noi Bai)",
    "SGN": "Ho-Chi-Minh-Stadt / Saigon (Tan Son Nhat)",
    # Asian Stopover Hubs
    "KUL": "Kuala Lumpur",
    "TPE": "Taipeh (Taoyuan)",
    "HKG": "Hongkong",
    "PEK": "Peking (Capital)",
    "PKX": "Peking (Daxing)",
    "PVG": "Shanghai (Pudong)",
    "CAN": "Guangzhou (Baiyun)",
    "SZX": "Shenzhen (Bao'an)",
    "CTU": "Chengdu",
    "CKG": "Chongqing",
    # Transit Hubs
    "SIN": "Singapur (Changi)",
    "BKK": "Bangkok (Suvarnabhumi)",
    "DMK": "Bangkok (Don Mueang)",
}


def get_airport_name(code: str) -> str:
    """Returns 'City (CODE)' or 'CODE' if unknown."""
    if not code:
        return ""
    code_upper = code.strip().upper()
    city = AIRPORT_CITY_NAMES.get(code_upper)
    if city:
        return f"{city} ({code_upper})"
    return code_upper


def format_duration(minutes: int) -> str:
    """Formats minutes into 'X Std. Y Min.'."""
    if not minutes or minutes <= 0:
        return "ca. 11-14 Std."
    hours = minutes // 60
    mins = minutes % 60
    if mins == 0:
        return f"{hours} Std."
    return f"{hours} Std. {mins} Min."
