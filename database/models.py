"""
Data models for FlightSearch pipeline.
"""

from dataclasses import dataclass, field, asdict
from datetime import date, datetime
import hashlib
import json
from typing import List, Dict, Optional, Any


@dataclass
class FlightSegment:
    flight_number: str
    airline_code: str
    airline_name: str
    departure_airport: str
    arrival_airport: str
    departure_time: str  # ISO string or readable format
    arrival_time: str    # ISO string or readable format
    duration_minutes: Optional[int] = None
    layover_airports: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


from database.airport_names import get_airport_name, format_duration


@dataclass
class FlightLeg:
    """Represents one of the 3 major journey legs of the Multi-City trip:
    Leg 1: Europe -> Stopover Hub OR Europe -> Vietnam Entry
    Leg 2: Stopover Hub -> Vietnam Entry OR Vietnam Exit -> Stopover Hub
    Leg 3: Vietnam Exit -> Europe OR Stopover Hub -> Europe
    """
    origin: str
    destination: str
    departure_date: str  # YYYY-MM-DD
    arrival_date: str    # YYYY-MM-DD
    departure_time: str
    arrival_time: str
    price: float
    segments: List[FlightSegment] = field(default_factory=list)

    @property
    def origin_name(self) -> str:
        return get_airport_name(self.origin)

    @property
    def destination_name(self) -> str:
        return get_airport_name(self.destination)

    @property
    def total_duration_minutes(self) -> int:
        total = sum(s.duration_minutes or 0 for s in self.segments)
        if total > 0:
            return total
        # Default estimate based on leg type
        is_intra_asia = self.origin in {"KUL", "TPE", "PEK", "PKX", "PVG", "CAN", "SZX", "CTU", "CKG", "HKG", "HAN", "SGN"} and \
                         self.destination in {"KUL", "TPE", "PEK", "PKX", "PVG", "CAN", "SZX", "CTU", "CKG", "HKG", "HAN", "SGN"}
        return 190 if is_intra_asia else 780

    @property
    def duration_display(self) -> str:
        return format_duration(self.total_duration_minutes)

    @property
    def departure_time_display(self) -> str:
        if "T" in self.departure_time:
            t = self.departure_time.split("T")[1][:5]
            return f"{t} Uhr"
        return self.departure_time

    @property
    def arrival_time_display(self) -> str:
        if "T" in self.arrival_time:
            t = self.arrival_time.split("T")[1][:5]
            if self.arrival_date != self.departure_date:
                return f"{t} Uhr (+1 Tag)"
            return f"{t} Uhr"
        return self.arrival_time

    @property
    def airlines(self) -> List[str]:
        seen = []
        for s in self.segments:
            name = s.airline_name or s.airline_code
            if name not in seen:
                seen.append(name)
        return seen

    @property
    def layover_airports(self) -> List[str]:
        stops = []
        for i, s in enumerate(self.segments[:-1]):
            if s.arrival_airport not in stops:
                stops.append(s.arrival_airport)
        for s in self.segments:
            for l in s.layover_airports:
                if l not in stops:
                    stops.append(l)
        return stops

    def to_dict(self) -> Dict[str, Any]:
        return {
            "origin": self.origin,
            "destination": self.destination,
            "departure_date": self.departure_date,
            "arrival_date": self.arrival_date,
            "departure_time": self.departure_time,
            "arrival_time": self.arrival_time,
            "price": self.price,
            "airlines": self.airlines,
            "layover_airports": self.layover_airports,
            "segments": [s.to_dict() for s in self.segments],
        }


@dataclass
class Itinerary:
    pattern: str  # 'NO_STOPOVER', 'STOPOVER_OUTBOUND', 'STOPOVER_INBOUND', 'HUB_ROUNDTRIP', 'DOUBLE_STOPOVER'
    origin: str  # e.g. MUC
    return_airport: str  # e.g. STR (can be different or same)
    stopover_hub: str  # e.g. KUL (or "" for NO_STOPOVER)
    vietnam_entry: str  # HAN or SGN
    vietnam_exit: str   # SGN or HAN (open-jaw)
    outbound_date: str  # YYYY-MM-DD (start in Europe)
    return_arrival_date: str  # YYYY-MM-DD (touchdown in Europe)
    vietnam_days: int   # 12 - 14 days
    stopover_days: int  # 3 - 4 days (or 0 for NO_STOPOVER)
    total_price: float  # Total in EUR per person
    legs: List[FlightLeg] = field(default_factory=list)
    deep_links: Dict[str, str] = field(default_factory=dict)
    booking_token: Optional[str] = None
    second_stopover_hub: str = ""
    second_stopover_days: int = 0
    pricing_mode: str = "ONE_WAY_SUM"  # ONE_WAY_SUM, ROUNDTRIP_HUB_COMBO, ROUNDTRIP_DIRECT, MULTI_CITY_TICKET
    one_way_total_price: Optional[float] = None
    roundtrip_outer_price: Optional[float] = None
    multi_city_price: Optional[float] = None

    @property
    def is_top_deal(self) -> bool:
        return self.total_price <= 750.0

    @property
    def is_different_return(self) -> bool:
        return self.origin != self.return_airport

    @property
    def origin_name(self) -> str:
        return get_airport_name(self.origin)

    @property
    def return_airport_name(self) -> str:
        return get_airport_name(self.return_airport)

    @property
    def stopover_hub_name(self) -> str:
        return get_airport_name(self.stopover_hub) if self.stopover_hub else "Ohne Stopover"

    @property
    def second_stopover_hub_name(self) -> str:
        return get_airport_name(self.second_stopover_hub) if self.second_stopover_hub else ""

    @property
    def vietnam_entry_name(self) -> str:
        return get_airport_name(self.vietnam_entry)

    @property
    def vietnam_exit_name(self) -> str:
        return get_airport_name(self.vietnam_exit)

    @property
    def signature(self) -> str:
        """Deterministic unique hash for this itinerary combination."""
        flight_keys = []
        for leg in self.legs:
            for seg in leg.segments:
                flight_keys.append(f"{seg.flight_number}:{seg.departure_airport}->{seg.arrival_airport}")
        hub_part = self.stopover_hub
        if self.second_stopover_hub:
            hub_part = f"{self.stopover_hub}+{self.second_stopover_hub}"
        key_str = (
            f"{self.pattern}|{self.origin}|{self.return_airport}|{hub_part}|"
            f"{self.vietnam_entry}->{self.vietnam_exit}|"
            f"{self.outbound_date}|{self.return_arrival_date}|"
            f"{'|'.join(flight_keys)}"
        )
        return hashlib.sha256(key_str.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "signature": self.signature,
            "pattern": self.pattern,
            "origin": self.origin,
            "return_airport": self.return_airport,
            "stopover_hub": self.stopover_hub,
            "second_stopover_hub": self.second_stopover_hub,
            "vietnam_entry": self.vietnam_entry,
            "vietnam_exit": self.vietnam_exit,
            "outbound_date": self.outbound_date,
            "return_arrival_date": self.return_arrival_date,
            "vietnam_days": self.vietnam_days,
            "stopover_days": self.stopover_days,
            "second_stopover_days": self.second_stopover_days,
            "total_price": self.total_price,
            "pricing_mode": self.pricing_mode,
            "one_way_total_price": self.one_way_total_price,
            "roundtrip_outer_price": self.roundtrip_outer_price,
            "multi_city_price": self.multi_city_price,
            "is_top_deal": self.is_top_deal,
            "is_different_return": self.is_different_return,
            "legs": [leg.to_dict() for leg in self.legs],
            "deep_links": self.deep_links,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)
