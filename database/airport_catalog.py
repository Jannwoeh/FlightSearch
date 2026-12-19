"""
Geo-referenced Airport Catalog (DACH origin airports + global destinations & stopover hubs).
Supports Haversine proximity search so stopover hubs are selected dynamically near any destination.
"""

from dataclasses import dataclass
import math
from typing import Dict, Iterable, List, Optional, Sequence, Set


@dataclass(frozen=True)
class AirportRecord:
    iata: str
    name: str
    city: str
    country: str
    region: str
    lat: float
    lon: float
    is_origin_candidate: bool = False
    is_stopover_hub: bool = False


# Complete DACH origin catalog: all German commercial airports + Basel, Salzburg, Vienna, Zurich
DACH_ORIGIN_AIRPORTS: List[str] = [
    # Germany (DE)
    "FRA", "MUC", "BER", "DUS", "HAM", "CGN", "STR", "HAJ", "NUE",
    "LEJ", "DRS", "BRE", "DTM", "FMM", "FKB", "HHN", "SCN", "PAD",
    "FMO", "FDH", "RLG",
    # Switzerland / Austria / Tri-border
    "BSL", "SZG", "VIE", "ZRH",
]

AIRPORT_RECORDS: Sequence[AirportRecord] = (
    # --- Germany (DE) ---
    AirportRecord("FRA", "Frankfurt Airport", "Frankfurt am Main", "DE", "Europe", 50.0379, 8.5622, True, False),
    AirportRecord("MUC", "Munich Airport", "München", "DE", "Europe", 48.3537, 11.7750, True, False),
    AirportRecord("BER", "Berlin Brandenburg", "Berlin", "DE", "Europe", 52.3667, 13.5033, True, False),
    AirportRecord("DUS", "Düsseldorf Airport", "Düsseldorf", "DE", "Europe", 51.2895, 6.7668, True, False),
    AirportRecord("HAM", "Hamburg Airport", "Hamburg", "DE", "Europe", 53.6304, 9.9882, True, False),
    AirportRecord("CGN", "Cologne Bonn Airport", "Köln/Bonn", "DE", "Europe", 50.8659, 7.1427, True, False),
    AirportRecord("STR", "Stuttgart Airport", "Stuttgart", "DE", "Europe", 48.6899, 9.2220, True, False),
    AirportRecord("HAJ", "Hannover Airport", "Hannover", "DE", "Europe", 52.4611, 9.6851, True, False),
    AirportRecord("NUE", "Nuremberg Airport", "Nürnberg", "DE", "Europe", 49.4987, 11.0669, True, False),
    AirportRecord("LEJ", "Leipzig/Halle Airport", "Leipzig/Halle", "DE", "Europe", 51.4324, 12.2416, True, False),
    AirportRecord("DRS", "Dresden Airport", "Dresden", "DE", "Europe", 51.1328, 13.7672, True, False),
    AirportRecord("BRE", "Bremen Airport", "Bremen", "DE", "Europe", 53.0475, 8.7867, True, False),
    AirportRecord("DTM", "Dortmund Airport", "Dortmund", "DE", "Europe", 51.5183, 7.6122, True, False),
    AirportRecord("FMM", "Memmingen Airport", "Memmingen (Allgäu)", "DE", "Europe", 47.9888, 10.2395, True, False),
    AirportRecord("FKB", "Karlsruhe/Baden-Baden", "Karlsruhe/Baden-Baden", "DE", "Europe", 48.7794, 8.0805, True, False),
    AirportRecord("HHN", "Frankfurt-Hahn", "Frankfurt-Hahn", "DE", "Europe", 49.9487, 7.2639, True, False),
    AirportRecord("SCN", "Saarbrücken Airport", "Saarbrücken", "DE", "Europe", 49.2146, 7.1095, True, False),
    AirportRecord("PAD", "Paderborn Lippstadt", "Paderborn", "DE", "Europe", 51.6141, 8.6163, True, False),
    AirportRecord("FMO", "Münster Osnabrück", "Münster/Osnabrück", "DE", "Europe", 52.1346, 7.6848, True, False),
    AirportRecord("FDH", "Friedrichshafen Airport", "Friedrichshafen", "DE", "Europe", 47.6713, 9.5115, True, False),
    AirportRecord("RLG", "Rostock-Laage Airport", "Rostock", "DE", "Europe", 53.9182, 12.2783, True, False),
    # --- Basel, Salzburg, Vienna, Zurich ---
    AirportRecord("BSL", "EuroAirport Basel-Mulhouse-Freiburg", "Basel", "CH", "Europe", 47.5900, 7.5299, True, False),
    AirportRecord("SZG", "Salzburg Airport", "Salzburg", "AT", "Europe", 47.7933, 13.0043, True, False),
    AirportRecord("VIE", "Vienna International", "Wien", "AT", "Europe", 48.1103, 16.5697, True, False),
    AirportRecord("ZRH", "Zurich Airport", "Zürich", "CH", "Europe", 47.4582, 8.5555, True, False),
    # --- Vietnam & Southeast Asia ---
    AirportRecord("HAN", "Noi Bai International", "Hanoi (Noi Bai)", "VN", "Asia", 21.2212, 105.8072, False, False),
    AirportRecord("SGN", "Tan Son Nhat International", "Ho-Chi-Minh-Stadt / Saigon (Tan Son Nhat)", "VN", "Asia", 10.8188, 106.6519, False, False),
    AirportRecord("DAD", "Da Nang International", "Da Nang", "VN", "Asia", 16.0439, 108.1994, False, False),
    AirportRecord("KUL", "Kuala Lumpur International", "Kuala Lumpur", "MY", "Asia", 2.7456, 101.7072, False, True),
    AirportRecord("SIN", "Singapore Changi", "Singapur (Changi)", "SG", "Asia", 1.3644, 103.9915, False, True),
    AirportRecord("BKK", "Suvarnabhumi", "Bangkok (Suvarnabhumi)", "TH", "Asia", 13.6900, 100.7501, False, True),
    AirportRecord("DMK", "Don Mueang", "Bangkok (Don Mueang)", "TH", "Asia", 13.9126, 100.6067, False, True),
    AirportRecord("MNL", "Ninoy Aquino International", "Manila", "PH", "Asia", 14.5086, 121.0194, False, True),
    AirportRecord("CGK", "Soekarno-Hatta International", "Jakarta", "ID", "Asia", -6.1256, 106.6559, False, True),
    AirportRecord("DPS", "Ngurah Rai International", "Bali (Denpasar)", "ID", "Asia", -8.7482, 115.1672, False, False),
    # --- East Asia ---
    AirportRecord("TPE", "Taiwan Taoyuan International", "Taipeh (Taoyuan)", "TW", "Asia", 25.0777, 121.2328, False, True),
    AirportRecord("HKG", "Hong Kong International", "Hongkong", "HK", "Asia", 22.3080, 113.9185, False, True),
    AirportRecord("PEK", "Beijing Capital International", "Peking (Capital)", "CN", "Asia", 40.0799, 116.6031, False, True),
    AirportRecord("PKX", "Beijing Daxing International", "Peking (Daxing)", "CN", "Asia", 39.5098, 116.4105, False, True),
    AirportRecord("PVG", "Shanghai Pudong International", "Shanghai (Pudong)", "CN", "Asia", 31.1443, 121.8083, False, True),
    AirportRecord("CAN", "Guangzhou Baiyun International", "Guangzhou (Baiyun)", "CN", "Asia", 23.3924, 113.2988, False, True),
    AirportRecord("SZX", "Shenzhen Bao'an International", "Shenzhen (Bao'an)", "CN", "Asia", 22.6393, 113.8107, False, True),
    AirportRecord("CTU", "Chengdu Shuangliu", "Chengdu", "CN", "Asia", 30.5785, 103.9471, False, True),
    AirportRecord("CKG", "Chongqing Jiangbei", "Chongqing", "CN", "Asia", 29.7192, 106.6417, False, True),
    AirportRecord("ICN", "Incheon International", "Seoul (Incheon)", "KR", "Asia", 37.4602, 126.4407, False, True),
    AirportRecord("NRT", "Narita International", "Tokio (Narita)", "JP", "Asia", 35.7720, 140.3929, False, True),
    AirportRecord("HND", "Haneda Airport", "Tokio (Haneda)", "JP", "Asia", 35.5494, 139.7798, False, True),
    AirportRecord("KIX", "Kansai International", "Osaka (Kansai)", "JP", "Asia", 34.4347, 135.2441, False, True),
    AirportRecord("FUK", "Fukuoka Airport", "Fukuoka", "JP", "Asia", 33.5859, 130.4507, False, False),
    # --- South Asia & Oceania ---
    AirportRecord("DEL", "Indira Gandhi International", "Neu-Delhi", "IN", "Asia", 28.5562, 77.1000, False, True),
    AirportRecord("BOM", "Chhatrapati Shivaji Maharaj", "Mumbai", "IN", "Asia", 19.0896, 72.8656, False, True),
    AirportRecord("CMB", "Bandaranaike International", "Colombo", "LK", "Asia", 7.1808, 79.8841, False, True),
    AirportRecord("SYD", "Sydney Kingsford Smith", "Sydney", "AU", "Oceania", -33.9399, 151.1753, False, True),
    AirportRecord("MEL", "Melbourne Airport", "Melbourne", "AU", "Oceania", -37.6690, 144.8410, False, True),
    AirportRecord("AKL", "Auckland Airport", "Auckland", "NZ", "Oceania", -37.0082, 174.7850, False, True),
    # --- Americas ---
    AirportRecord("JFK", "John F. Kennedy International", "New York (JFK)", "US", "North America", 40.6413, -73.7781, False, True),
    AirportRecord("EWR", "Newark Liberty International", "New York (Newark)", "US", "North America", 40.6895, -74.1745, False, True),
    AirportRecord("ORD", "O'Hare International", "Chicago (O'Hare)", "US", "North America", 41.9742, -87.9073, False, True),
    AirportRecord("LAX", "Los Angeles International", "Los Angeles", "US", "North America", 33.9416, -118.4085, False, True),
    AirportRecord("SFO", "San Francisco International", "San Francisco", "US", "North America", 37.6213, -122.3790, False, True),
    AirportRecord("YYZ", "Toronto Pearson", "Toronto", "CA", "North America", 43.6777, -79.6248, False, True),
    AirportRecord("YVR", "Vancouver International", "Vancouver", "CA", "North America", 49.1947, -123.1792, False, True),
    AirportRecord("MEX", "Mexico City International", "Mexiko-Stadt", "MX", "North America", 19.4361, -99.0719, False, True),
    AirportRecord("BOG", "El Dorado International", "Bogotá", "CO", "South America", 4.7016, -74.1469, False, True),
    AirportRecord("GRU", "São Paulo/Guarulhos", "São Paulo", "BR", "South America", -23.4356, -46.4731, False, True),
    # --- Africa & European Transit ---
    AirportRecord("JNB", "O. R. Tambo International", "Johannesburg", "ZA", "Africa", -26.1392, 28.2460, False, True),
    AirportRecord("CPT", "Cape Town International", "Kapstadt", "ZA", "Africa", -33.9715, 18.6021, False, False),
    AirportRecord("NBO", "Jomo Kenyatta International", "Nairobi", "KE", "Africa", -1.3192, 36.9278, False, True),
    AirportRecord("IST", "Istanbul Airport", "Istanbul", "TR", "Europe", 41.2753, 28.7519, False, True),
    AirportRecord("HEL", "Helsinki-Vantaa", "Helsinki", "FI", "Europe", 60.3172, 24.9633, False, True),
)

AIRPORT_CATALOG: Dict[str, AirportRecord] = {rec.iata: rec for rec in AIRPORT_RECORDS}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers between two WGS-84 coordinates."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def find_nearby_stopover_hubs(
    destinations: Iterable[str],
    max_distance_km: float = 3000.0,
    min_distance_km: float = 300.0,
    forbidden: Optional[Set[str]] = None,
    catalog: Optional[Dict[str, AirportRecord]] = None,
    limit: Optional[int] = None,
) -> List[str]:
    """
    Dynamically select stopover hubs geographically close to ANY configured destination(s).
    Excludes the destination airports themselves, same-metro airports (< min_distance_km),
    and any forbidden stopover airports. Results are sorted by minimum distance.
    """
    active_catalog = catalog if catalog is not None else AIRPORT_CATALOG
    dest_codes = {d.strip().upper() for d in destinations if d and d.strip()}
    dest_records = [active_catalog[c] for c in dest_codes if c in active_catalog]
    if not dest_records:
        return []

    blocked = {f.strip().upper() for f in (forbidden or set())} | dest_codes
    scored: List[tuple[float, str]] = []

    for iata, rec in active_catalog.items():
        if not rec.is_stopover_hub or iata in blocked:
            continue
        min_dist = min(haversine_km(rec.lat, rec.lon, d.lat, d.lon) for d in dest_records)
        if min_distance_km <= min_dist <= max_distance_km:
            scored.append((min_dist, iata))

    scored.sort(key=lambda item: (item[0], item[1]))
    hubs = [iata for _, iata in scored]
    if limit is not None and limit > 0:
        return hubs[:limit]
    return hubs
