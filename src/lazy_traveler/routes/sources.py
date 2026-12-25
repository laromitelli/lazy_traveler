"""Route sources per operator (docs/ROUTE_NETWORK.md, N2). Each returns the routes it found from Italy;
the refresh decides whether to keep them."""

import asyncio
import json
import re
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from lazy_traveler.net import HTML, WIZZ_HEADERS
from lazy_traveler.routes.fetch import Fetcher, FormatChanged, json_of
from lazy_traveler.routes.store import CityMatcher, Found, Index

RYANAIR_ROUTES = "https://www.ryanair.com/api/views/locate/searchWidget/routes/en/airport/{code}"
WIZZ_HOME = "https://wizzair.com/en-gb"
WIZZ_MAP = "https://be.wizzair.com/{version}/Api/asset/map?languageCode=en-gb"
EASYJET_ROUTEMAP = "https://www.easyjet.com/en/routemap"
FLIXBUS_REACHABLE = "https://global.api.flixbus.com/cms/cities/{code}/reachable?language=en&limit=5000"
TRENITALIA_SOLUTIONS = "https://www.lefrecce.it/Channels.Website.BFF.WEB/website/ticket/solutions"
BUS = re.compile(r"bus|link", re.I)
NO_SOLUTIONS = frozenset({400})  # Trenitalia answers 400 when a search finds nothing
WIZZ_VERSION = re.compile(r"be\.wizzair\.com/([0-9.]+)")


def _field(obj: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(obj, dict) or key not in obj:
            raise FormatChanged(f"missing {'.'.join(path)}")
        obj = obj[key]
    return obj


class Unknown:
    """Destination codes we have no city for: reported in the run note, not stored."""

    def __init__(self) -> None:
        self.codes: set[str] = set()

    def note(self) -> str:
        return (
            f"no city for {len(self.codes)} codes: {', '.join(sorted(self.codes)[:10])}" if self.codes else ""
        )


async def ryanair(f: Fetcher, idx: Index, unknown: Unknown) -> list[Found]:
    async def one(code: str) -> list[Found]:
        r = await f.get(RYANAIR_ROUTES.format(code=code))
        if r is None:
            return []
        data = json_of(r)
        if not isinstance(data, list):
            raise FormatChanged("ryanair routes: not a list")
        out = []
        for x in data:
            if x.get("operator", "FR") != "FR":
                continue
            to = _field(x, "arrivalAirport", "code")
            to_city = idx.airport("ryanair", to)
            if to_city is None:
                unknown.codes.add(to)
                continue
            out.append(
                Found(
                    "ryanair",
                    code,
                    to,
                    idx.code_city[("ryanair", code)],
                    to_city,
                    "plane",
                    bool(x.get("seasonal")),
                )
            )
        return out

    results = await asyncio.gather(*(one(c) for c in idx.italian_codes("ryanair")))
    return [x for xs in results for x in xs]


def wizz_routes(cities: list[dict[str, Any]], idx: Index, unknown: Unknown) -> list[Found]:
    """Direct flights from Italian airports in the Wizz Air map. A metropolitan area code (MIL, LON, ...)
    is expanded to the airports with that `mac` in the same map."""
    real = [c for c in cities if not c.get("isFakeStation")]
    by_mac: dict[str, list[str]] = {}
    for c in real:
        if c.get("mac"):
            by_mac.setdefault(c["mac"], []).append(c["iata"])
    italian = set(idx.italian_codes("wizzair"))
    out: dict[tuple[str, str], Found] = {}
    for c in real:
        frm = c["iata"]
        if frm not in italian:
            continue
        for conn in c.get("connections", []):
            if not conn.get("isDirectFlight"):
                continue
            code = conn["iata"]
            targets = [code] if idx.airport("wizzair", code) else by_mac.get(code, [code])
            for to in targets:
                to_city = idx.airport("wizzair", to)
                if to_city is None:
                    unknown.codes.add(to)
                elif to != frm:
                    out[(frm, to)] = Found(
                        "wizzair", frm, to, idx.code_city[("wizzair", frm)], to_city, "plane"
                    )
    return list(out.values())


async def wizzair(f: Fetcher, idx: Index, unknown: Unknown) -> list[Found]:
    home = await f.get(WIZZ_HOME, headers=HTML)
    if home is None:
        return []
    m = WIZZ_VERSION.search(home.text)
    if not m:
        raise FormatChanged("wizzair: API version not found on the home page")
    r = await f.get(WIZZ_MAP.format(version=m.group(1)), headers=WIZZ_HEADERS)
    if r is None:
        return []
    cities = _field(json_of(r), "cities")
    return wizz_routes(cities, idx, unknown)


def easyjet_airports(html: str) -> list[dict[str, Any]]:
    """The airport list with `dests`, embedded as JSON in the route map page."""
    start = html.rfind('[{"code"', 0, html.find('"dests"'))
    if start < 0:
        raise FormatChanged("easyjet: airport list not found in the route map page")
    depth = 0
    for end in range(start, len(html)):
        depth += {"[": 1, "]": -1}.get(html[end], 0)
        if depth == 0:
            data = json.loads(html[start : end + 1])
            if isinstance(data, list):
                return data
            break
    raise FormatChanged("easyjet: airport list is not a JSON list")


def easyjet_routes(airports: list[dict[str, Any]], idx: Index, unknown: Unknown) -> list[Found]:
    italian = set(idx.italian_codes("easyjet"))
    out = []
    for a in airports:
        if a["code"] not in italian:
            continue
        for to in a.get("dests", []):
            to_city = idx.airport("easyjet", to)
            if to_city is None:
                unknown.codes.add(to)
                continue
            out.append(
                Found("easyjet", a["code"], to, idx.code_city[("easyjet", a["code"])], to_city, "plane")
            )
    return out


async def easyjet(f: Fetcher, idx: Index, unknown: Unknown) -> list[Found]:
    r = await f.get(EASYJET_ROUTEMAP, headers=HTML)
    return easyjet_routes(easyjet_airports(r.text), idx, unknown) if r else []


def flixbus_routes(
    code: str, from_city: str, result: Iterable[dict[str, Any]], match: CityMatcher
) -> list[Found]:
    """Direct destinations (`interconnection` false). A destination with no bus (FlixTrain only) is a
    train (S6); one with both is stored as bus and the price search sets the type per ride."""
    out = []
    for d in result:
        if d.get("interconnection") is not False:
            continue
        loc = _field(d, "location")
        to_city = match.city_for(d["uuid"], d["name"], d["country"].upper(), loc["lat"], loc["lon"])
        if to_city == from_city:
            continue
        kind = "bus" if "bus" in d.get("transportation_category", ["bus"]) else "train"
        out.append(Found("flixbus", code, d["uuid"], from_city, to_city, kind))
    return out


async def flixbus(f: Fetcher, idx: Index, match: CityMatcher) -> list[Found]:
    async def one(code: str, city: str) -> list[Found]:
        r = await f.get(FLIXBUS_REACHABLE.format(code=code))
        return flixbus_routes(code, city, _field(json_of(r), "result"), match) if r else []

    results = await asyncio.gather(*(one(code, city) for code, city in idx.origin_codes("flixbus")))
    return [x for xs in results for x in xs]


def probe_day(today: date) -> date:
    """A Wednesday about six weeks ahead (N2)."""
    d = today + timedelta(days=45)
    return d + timedelta(days=(2 - d.weekday()) % 7)


def trenitalia_body(a: str, b: str, day: date, offset: int) -> dict[str, Any]:
    return {
        "departureLocationId": int(a),
        "arrivalLocationId": int(b),
        "departureTime": f"{day.isoformat()}T00:00:00.000",
        "adults": 1,
        "children": 0,
        "criteria": {
            "frecceOnly": False,
            "regionalOnly": False,
            "intercityOnly": False,
            "tourismOnly": False,
            "noChanges": True,
            "order": "DEPARTURE_DATE",
            "offset": offset,
            "limit": 10,
        },
        "advancedSearchRequest": {"bestFare": False, "bikeFilter": False},
    }


def has_direct_train(solutions: list[dict[str, Any]]) -> bool:
    """A direct train: one node, and that node is not a bus (FrecciaLink, replacement bus)."""
    for s in solutions:
        nodes = s.get("solution", {}).get("nodes") or []
        if len(nodes) == 1 and not BUS.search((nodes[0].get("train") or {}).get("trainCategory") or ""):
            return True
    return False


async def trenitalia_direct(f: Fetcher, a: str, b: str, day: date, max_pages: int = 3) -> bool | None:
    """True if a direct train runs from a to b that day, None if a request failed."""
    for page in range(max_pages):
        r = await f.post(TRENITALIA_SOLUTIONS, trenitalia_body(a, b, day, page * 10), accept=NO_SOLUTIONS)
        if r is None:
            return None
        data = json_of(r)
        if r.status_code == 400:
            # "There are no travel solutions with the selected search criteria": a normal answer
            if isinstance(data, dict) and data.get("type") == "ERROR":
                return False
            raise FormatChanged("trenitalia: unexpected 400 answer")
        sols = data.get("solutions") or []
        if has_direct_train(sols):
            return True
        if len(sols) < 10:
            return False
    return False
