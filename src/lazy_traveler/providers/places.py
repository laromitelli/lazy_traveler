"""Stops and destinations for a starting city, read from the reference data and the route network."""

import sqlite3
from collections import defaultdict
from datetime import date, timedelta

from lazy_traveler.geo import km
from lazy_traveler.providers.base import Destination, Stop

STOPS_SQL = """
SELECT ol.code, coalesce(h.name, ol.operator_name, c.name_en) AS name, c.id AS city, c.timezone, c.country
FROM operator_location ol JOIN city c ON c.id = ol.city_id LEFT JOIN hub h ON h.id = ol.hub_id
WHERE ol.operator = ? AND ol.code IN ({codes})
"""


def _stops(con: sqlite3.Connection, operator: str, codes: set[str]) -> dict[str, Stop]:
    if not codes:
        return {}
    marks = ",".join("?" * len(codes))
    rows = con.execute(STOPS_SQL.format(codes=marks), (operator, *sorted(codes)))
    out: dict[str, Stop] = {}
    for r in rows:
        out.setdefault(r["code"], Stop(r["code"], r["name"], r["city"], r["timezone"], r["country"]))
    return out


def origin_stops(con: sqlite3.Connection, operator: str, city: str) -> tuple[Stop, ...]:
    codes = {r[0] for r in con.execute(
        "SELECT code FROM operator_location WHERE operator = ? AND city_id = ?", (operator, city))}  # fmt: skip
    return tuple(sorted(_stops(con, operator, codes).values(), key=lambda s: s.code))


def city_size(con: sqlite3.Connection) -> dict[str, int]:
    """A stand-in for city size: direct routes reaching the city, by any operator from any starting city.
    Counted as arrivals because the route table holds routes from the Italian starting cities only, so a
    foreign hub (Paris, Zurich) has few departures in it but many arrivals. Busy cities also tend to have
    the cheapest fares."""
    return dict(con.execute("SELECT to_city, count(*) FROM route GROUP BY to_city").fetchall())


def by_size(dests: list[Destination], size: dict[str, int]) -> list[Destination]:
    """Biggest destination cities first, farther first among equals. Searches ask the first ones when an
    operator has more destinations than its cap (P4)."""
    return sorted(dests, key=lambda d: (-size.get(d.city, 0), -d.distance_km, d.city))


def destinations(con: sqlite3.Connection, operator: str, city: str, *, today: date | None = None,
                 max_age_days: int = 60, min_km: float = 0) -> list[Destination]:  # fmt: skip
    """Destination cities with a direct route from `city`, farthest first, routes seen recently (N3)."""
    since = ((today or date.today()) - timedelta(days=max_age_days)).isoformat()
    rows = con.execute(
        "SELECT from_code, to_code, to_city FROM route WHERE operator = ? AND from_city = ? AND last_seen >= ?",
        (operator, city, since),
    ).fetchall()
    routes: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for r in rows:
        routes[r["to_city"]].append((r["from_code"], r["to_code"]))
    stops = _stops(con, operator, {to for pairs in routes.values() for _, to in pairs})
    coords = {r["id"]: (r["lat"], r["lon"]) for r in con.execute("SELECT id, lat, lon FROM city")}
    home = coords[city]
    out = []
    for to_city, pairs in routes.items():
        if to_city not in coords:
            continue
        d = km(*home, *coords[to_city])
        if d < min_km:
            continue
        dest_stops = tuple(sorted({stops[to] for _, to in pairs if to in stops}, key=lambda s: s.code))
        out.append(
            Destination(to_city, dest_stops, round(d, 1), tuple(sorted(set(pairs))), indicative_eur=None)
        )
    return sorted(out, key=lambda x: -x.distance_km)
