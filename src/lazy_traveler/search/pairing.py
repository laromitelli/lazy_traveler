"""Filter legs and pair them into trips (P3 steps 7-9)."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from lazy_traveler.providers.base import Leg, in_hours
from lazy_traveler.search.models import SearchInput, Trip

UNKNOWN_ARRIVAL = timedelta(hours=3)  # Wizz Air gives no arrival time: assume this flight length


@dataclass(frozen=True)
class CityInfo:
    name: str
    country: str
    distance_km: float


def usable(leg: Leg, s: SearchInput) -> bool:
    """Departure on the asked day, inside the asked hours, in local time at the departure point."""
    day, hours = (s.out_date, s.out_hours) if leg.direction == "out" else (s.back_date, s.back_hours)
    return leg.type in s.types and leg.departure.date() == day and in_hours(leg.departure, hours)


def fees(out: Leg, back: Leg | None) -> Decimal:
    """One FlixBus booking covers both legs: its fee counts once (S6)."""
    if back is None:
        return out.fee_eur
    if out.operator == back.operator == "flixbus":
        return max(out.fee_eur, back.fee_eur)
    return out.fee_eur + back.fee_eur


def fits_same_day(out: Leg, back: Leg, gap_min: int) -> bool:
    if out.departure.date() != back.departure.date():
        return True
    arrival = out.arrival or out.departure + UNKNOWN_ARRIVAL
    return back.departure >= arrival + timedelta(minutes=gap_min)


def one_way_trip(city: str, info: CityInfo, leg: Leg) -> Trip:
    f = fees(leg, None)
    return Trip(city, info.name, info.country, info.distance_km, leg, None, leg.price_eur + f, f)


def best_trip(city: str, info: CityInfo, outs: list[Leg], backs: list[Leg], gap_min: int) -> Trip | None:
    """The cheapest valid pair; ties: shorter travel time."""
    best: tuple[Decimal, int, Trip] | None = None
    for o in sorted(outs, key=lambda leg: leg.price_eur):
        if best and o.price_eur > best[0]:
            break
        for b in sorted(backs, key=lambda leg: leg.price_eur):
            if not fits_same_day(o, b, gap_min):
                continue
            f = fees(o, b)
            total = o.price_eur + b.price_eur + f
            trip = Trip(city, info.name, info.country, info.distance_km, o, b, total, f)
            if best is None or (total, trip.travel_min) < best[:2]:
                best = (total, trip.travel_min, trip)
            break  # later backs only cost more
    return best[2] if best else None


def pair(legs: Iterable[Leg], s: SearchInput, cities: dict[str, CityInfo], gap_min: int) -> dict[str, Trip]:
    """Best trip per destination city. Legs to or from cities not in `cities` are ignored."""
    outs: dict[str, list[Leg]] = defaultdict(list)
    backs: dict[str, list[Leg]] = defaultdict(list)
    for leg in legs:
        if not usable(leg, s):
            continue
        if leg.direction == "out" and leg.from_city == s.origin and leg.to_city in cities:
            outs[leg.to_city].append(leg)
        elif leg.direction == "back" and leg.to_city == s.origin and leg.from_city in cities:
            backs[leg.from_city].append(leg)
    trips = {}
    if s.one_way:
        for city, legs_out in outs.items():
            trips[city] = min((one_way_trip(city, cities[city], x) for x in legs_out),
                              key=lambda t: (t.total_eur, t.travel_min))  # fmt: skip
        return trips
    for city in outs.keys() & backs.keys():
        if t := best_trip(city, cities[city], outs[city], backs[city], gap_min):
            trips[city] = t
    return trips


def ranked(trips: Iterable[Trip], limit: int) -> list[Trip]:
    return sorted(trips, key=lambda t: (t.total_eur, t.travel_min, t.city))[:limit]


def same_service(legs: list[Leg]) -> list[Leg]:
    """One leg per train or flight: a train stopping at two stations of the city (Milano Rogoredo and Porta
    Garibaldi) is one option, not two. Keeps the cheapest, then the shorter ride. Legs without a service
    number (FlixBus, Wizz Air) are all kept."""
    best: dict[tuple[str, str, str, object], Leg] = {}
    kept = []
    for leg in sorted(
        legs, key=lambda x: (x.price_eur, x.duration_min if x.duration_min is not None else 10**6)
    ):
        if not leg.service:
            kept.append(leg)
            continue
        key = (leg.operator, leg.direction, leg.service, leg.departure.date())
        if key not in best:
            best[key] = leg
            kept.append(leg)
    return kept


def options(
    legs: Iterable[Leg], s: SearchInput, city: str, info: CityInfo, gap_min: int, limit: int
) -> list[Trip]:
    """With a chosen destination: the cheapest outbound + return combinations to it, not only the best one."""
    outs = [
        x
        for x in legs
        if usable(x, s) and x.direction == "out" and x.from_city == s.origin and x.to_city == city
    ]
    backs = [
        x
        for x in legs
        if usable(x, s) and x.direction == "back" and x.from_city == city and x.to_city == s.origin
    ]
    outs, backs = same_service(outs), same_service(backs)
    trips = []
    if s.one_way:
        trips = [one_way_trip(city, info, o) for o in outs]
        trips.sort(key=lambda t: (t.total_eur, t.travel_min, t.out.departure))
        return trips[:limit]
    for o in outs:
        for b in backs:
            if fits_same_day(o, b, gap_min):
                f = fees(o, b)
                trips.append(
                    Trip(
                        city,
                        info.name,
                        info.country,
                        info.distance_km,
                        o,
                        b,
                        o.price_eur + b.price_eur + f,
                        f,
                    )
                )
    trips.sort(key=lambda t: (t.total_eur, t.travel_min, t.out.departure, t.legs[-1].departure))
    return trips[:limit]
