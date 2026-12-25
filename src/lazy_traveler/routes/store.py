"""Reading codes and cities for the refresh, and writing its results with the N3 rules."""

import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from lazy_traveler.geo import km, norm, slug

DELETE_AFTER_DAYS = 180  # N3: rows not seen for this long are deleted
PARTIAL_BELOW = 0.7  # N3: fewer than 70 % of the routes seen before = partial
ACTIVE_DAYS = 60  # routes seen within this many days count as "the routes the operator had"
MATCH_KM = 25  # FlixBus destination -> city, by name within this distance
AIRPORT_STOP_KM = 5  # a stop named "... Airport" this close to an airport belongs to its city
AIRPORT_WORDS = re.compile(r"\b(airport|aeroporto|aeropuerto|aeroport|flughafen|lotnisko|letiste)\b")


@dataclass(frozen=True)
class Found:
    operator: str
    from_code: str
    to_code: str
    from_city: str
    to_city: str
    type: str
    seasonal: bool = False


@dataclass
class Run:
    operator: str
    started: str
    status: str = "ok"
    requests: int = 0
    routes_found: int = 0
    note: str = ""


@dataclass(frozen=True)
class Spot:
    id: str
    lat: float
    lon: float


@dataclass
class NewCity:
    row: dict[str, object]
    oploc: list[dict[str, object]] = field(default_factory=list)


class Index:
    """What the refresh needs from the reference data, loaded once."""

    def __init__(self, con: sqlite3.Connection) -> None:
        self.con = con
        self.airport_city = {
            r["iata"]: r["city_id"]
            for r in con.execute(
                "SELECT h.iata, hc.city_id FROM hub h JOIN hub_city hc ON hc.hub_id = h.id "
                "WHERE h.type = 'airport' AND hc.role = 'primary'"
            )
        }
        self.country = {r["id"]: r["country"] for r in con.execute("SELECT id, country FROM city")}
        self.code_city: dict[tuple[str, str], str] = {}
        for r in con.execute("SELECT operator, code, city_id FROM operator_location ORDER BY added_by"):
            self.code_city.setdefault((r["operator"], r["code"]), r["city_id"])

    def italian_codes(self, operator: str) -> list[str]:
        return sorted(
            code
            for (op, code), city in self.code_city.items()
            if op == operator and self.country.get(city) == "IT"
        )

    def origin_codes(self, operator: str) -> list[tuple[str, str]]:
        """(code, city) for the starting cities an operator serves."""
        rows = self.con.execute(
            "SELECT ol.code, ol.city_id FROM operator_location ol JOIN city c ON c.id = ol.city_id "
            "WHERE ol.operator = ? AND c.is_origin = 1 AND ol.added_by = 'reference' ORDER BY ol.city_id, ol.code",
            (operator,),
        )
        return [(r["code"], r["city_id"]) for r in rows]

    def airport(self, operator: str, iata: str) -> str | None:
        return self.code_city.get((operator, iata)) or self.airport_city.get(iata)


class CityMatcher:
    """Finds the city for a FlixBus destination (docs/ROUTE_NETWORK.md, N2): a city we already have,
    else a GeoNames place within 25 km with that name, else a new city made from the stop itself."""

    def __init__(self, con: sqlite3.Connection, operator: str) -> None:
        self.con, self.operator = con, operator
        self.cities: dict[str, list[Spot]] = {}
        self.ids: set[str] = set()
        for c in con.execute("SELECT id, name_en, name_local, aliases, lat, lon FROM city"):
            self.ids.add(c["id"])
            for n in {norm(c["name_en"]), norm(c["name_local"]), *map(norm, json.loads(c["aliases"]))}:
                self.cities.setdefault(n, []).append(Spot(c["id"], c["lat"], c["lon"]))
        self.known: dict[str, str] = {
            r["code"]: r["city_id"]
            for r in con.execute(
                "SELECT code, city_id FROM operator_location WHERE operator = ?", (operator,)
            )
        }
        self.airports = [
            Spot(r["city_id"], r["lat"], r["lon"])
            for r in con.execute(
                "SELECT hc.city_id, h.lat, h.lon FROM hub h JOIN hub_city hc ON hc.hub_id = h.id "
                "WHERE h.type = 'airport' AND hc.role = 'primary' AND h.lat IS NOT NULL"
            )
        ]
        self.new: dict[str, NewCity] = {}
        self._tz_cache: dict[str, list[sqlite3.Row]] = {}

    def city_for(self, code: str, name: str, country: str, lat: float, lon: float) -> str:
        if code in self.known:
            return self.known[code]
        cid = (
            self._airport(name, lat, lon)
            or self._existing(name, lat, lon)
            or self._from_place(name, lat, lon)
            or self._own(name, country, lat, lon)
        )
        self.known[code] = cid
        oploc: dict[str, object] = {
            "operator": self.operator,
            "code": code,
            "level": "city",
            "city_id": cid,
            "hub_id": None,
            "operator_name": name,
            "verified": 1,
        }
        self.new.setdefault(cid, NewCity({})).oploc.append(oploc)
        return cid

    def new_city_count(self) -> int:
        return sum(1 for n in self.new.values() if n.row)

    def _airport(self, name: str, lat: float, lon: float) -> str | None:
        """A stop at an airport belongs to the airport's city (R4): 'Milan Malpensa Airport' -> Milan."""
        if not AIRPORT_WORDS.search(norm(name)):
            return None
        near = [(km(lat, lon, a.lat, a.lon), a.id) for a in self.airports]
        near = [x for x in near if x[0] <= AIRPORT_STOP_KM]
        return min(near)[1] if near else None

    def _existing(self, name: str, lat: float, lon: float) -> str | None:
        near = [(km(lat, lon, c.lat, c.lon), c.id) for c in self.cities.get(norm(name), [])]
        near = [x for x in near if x[0] <= MATCH_KM]
        return str(min(near)[1]) if near else None

    def _from_place(self, name: str, lat: float, lon: float) -> str | None:
        rows = self.con.execute(
            "SELECT p.* FROM place_name n JOIN place p USING (geonames_id) WHERE n.name = ?", (norm(name),)
        ).fetchall()
        near = sorted((km(lat, lon, p["lat"], p["lon"]), -p["pop"], p["geonames_id"], p) for p in rows)
        near = [x for x in near if x[0] <= MATCH_KM]
        if not near:
            return None
        p = near[0][3]
        cid = self._add(
            p["name"],
            p["country"],
            p["lat"],
            p["lon"],
            p["timezone"],
            json.loads(p["aliases"]),
            f"geonames:{p['geonames_id']}",
        )
        return cid

    def _own(self, name: str, country: str, lat: float, lon: float) -> str:
        return self._add(
            name, country, lat, lon, self._timezone(country, lat, lon), [], f"{self.operator}:stop"
        )

    def _timezone(self, country: str, lat: float, lon: float) -> str:
        if country not in self._tz_cache:
            self._tz_cache[country] = self.con.execute(
                "SELECT lat, lon, timezone FROM place WHERE country = ?", (country,)
            ).fetchall()
        places = self._tz_cache[country]
        if not places:
            return "Europe/Rome"
        return str(min(places, key=lambda p: km(lat, lon, p["lat"], p["lon"]))["timezone"])

    def _add(
        self, name: str, country: str, lat: float, lon: float, tz: str, aliases: list[str], source: str
    ) -> str:
        cid = slug(name)
        for candidate in (
            cid,
            f"{cid}-{country.lower()}",
            f"{cid}-{country.lower()}-{round(lat)}-{round(lon)}",
        ):
            if candidate not in self.ids:
                cid = candidate
                break
        self.ids.add(cid)
        row = {
            "id": cid,
            "name_en": name,
            "name_local": name,
            "aliases": json.dumps(aliases, ensure_ascii=False),
            "country": country,
            "lat": lat,
            "lon": lon,
            "timezone": tz,
            "is_origin": 0,
            "source": source,
        }
        self.new[cid] = NewCity(row)
        for n in {norm(name), *map(norm, aliases)}:
            self.cities.setdefault(n, []).append(Spot(cid, lat, lon))
        return cid


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def active_routes(con: sqlite3.Connection, operator: str, today: date) -> int:
    since = (today - timedelta(days=ACTIVE_DAYS)).isoformat()
    row = con.execute("SELECT count(*) FROM route WHERE operator = ? AND last_seen >= ?", (operator, since))
    return int(row.fetchone()[0])


def judge(run: Run, errors: list[str], found: int, before: int) -> None:
    """Set run.status to failed or partial (N3); then nothing must be written."""
    if errors:
        run.status = "failed"
        run.note = f"{len(errors)} failed requests, e.g. {errors[0]}"
    elif before and found < PARTIAL_BELOW * before:
        run.status = "partial"
        run.note = f"found {found} routes, {before} before (under {PARTIAL_BELOW:.0%})"


def write_routes(
    con: sqlite3.Connection, found: list[Found], today: date, new_cities: Sequence[NewCity] = ()
) -> None:
    """Insert or touch routes (first_seen / last_seen), add new cities, delete stale rows. One transaction."""
    day = today.isoformat()
    with con:
        for nc in new_cities:
            if nc.row:
                con.execute(
                    "INSERT OR IGNORE INTO city (id, name_en, name_local, aliases, country, lat, lon, timezone, "
                    "is_origin, source, added_by) VALUES (:id, :name_en, :name_local, :aliases, :country, :lat, "
                    ":lon, :timezone, :is_origin, :source, 'routes')",
                    nc.row,
                )
            con.executemany(
                "INSERT OR IGNORE INTO operator_location (operator, code, level, city_id, hub_id, operator_name, "
                "verified, added_by) VALUES (:operator, :code, :level, :city_id, :hub_id, :operator_name, "
                ":verified, 'routes')",
                nc.oploc,
            )
        con.executemany(
            "INSERT INTO route (operator, from_code, to_code, from_city, to_city, type, seasonal, first_seen, "
            "last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (operator, from_code, to_code) DO UPDATE SET "
            "from_city = excluded.from_city, to_city = excluded.to_city, type = excluded.type, "
            "seasonal = excluded.seasonal, last_seen = excluded.last_seen",
            [
                (
                    f.operator,
                    f.from_code,
                    f.to_code,
                    f.from_city,
                    f.to_city,
                    f.type,
                    int(f.seasonal),
                    day,
                    day,
                )
                for f in found
            ],
        )
        cutoff = (today - timedelta(days=DELETE_AFTER_DAYS)).isoformat()
        con.execute("DELETE FROM route WHERE last_seen < ?", (cutoff,))


def record(con: sqlite3.Connection, run: Run) -> None:
    with con:
        con.execute(
            "INSERT INTO route_refresh (operator, started, finished, status, requests, routes_found, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (run.operator, run.started, now(), run.status, run.requests, run.routes_found, run.note),
        )
