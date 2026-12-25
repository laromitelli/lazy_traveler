"""`lazy-traveler live-check` (Q3): a few real requests per operator, to see that every adapter still
understands its operator. Never run in CI. About 2-4 requests per operator."""

import asyncio
import sqlite3
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from lazy_traveler.db import connect
from lazy_traveler.providers import all_providers, execute
from lazy_traveler.providers.base import Destination, Leg, ProviderError, TripQuery
from lazy_traveler.providers.http import OperatorClient
from lazy_traveler.providers.places import destinations, origin_stops

DESTINATIONS = 2  # per operator (Ryanair asks for all destinations of a home airport anyway)
# well-served destinations first, so "no service that day" doesn't hide a broken adapter
PREFERRED = ["rome", "naples", "london", "budapest", "paris", "barcelona", "bologna", "turin", "tirana"]


@dataclass
class Result:
    operator: str
    status: str  # ok | empty | error
    requests: int
    legs: int
    cheapest: Leg | None
    seconds: float
    note: str = ""


def pick(con: sqlite3.Connection, operator: str, city: str) -> list[Destination]:
    dests = {d.city: d for d in destinations(con, operator, city)}
    chosen = [dests[c] for c in PREFERRED if c in dests and c != city]
    if not chosen and operator == "trenitalia":
        # the route network may not have reached this city yet (nightly batches): ask for Rome or Milan
        target = "milan" if city == "rome" else "rome"
        stops = origin_stops(con, operator, target)
        home = origin_stops(con, operator, city)
        pairs = tuple((a.code, b.code) for a in home for b in stops)
        chosen = [Destination(target, stops, 0, pairs)] if pairs else []
    return (chosen or list(dests.values()))[:DESTINATIONS]


def check_dates(today: date) -> tuple[date, date]:
    """A Wednesday about six weeks ahead, back on Saturday: busy enough to have service everywhere."""
    d = today + timedelta(days=42)
    out = d + timedelta(days=(2 - d.weekday()) % 7)
    return out, out + timedelta(days=3)


async def check(db_path: Path, city: str, operators: list[str], today: date | None = None) -> list[Result]:
    out_date, back_date = check_dates(today or date.today())
    providers = all_providers()
    con = connect(db_path)
    results = []
    try:
        for name in operators:
            p = providers[name]
            stops = origin_stops(con, name, city)
            dests = pick(con, name, city)
            if not stops or not dests:
                results.append(Result(name, "error", 0, 0, None, 0, f"no codes or routes for {city}"))
                continue
            trip = TripQuery(city, stops, out_date, back_date)
            client = OperatorClient(name, p.limits)
            t0, legs, note = time.monotonic(), [], ""
            try:
                first = p.plan(trip, dests)[:1]
                for req in first:
                    out = await execute(p, client, req)
                    legs += out
                    for follow in p.follow_up(trip, req, out)[:1]:
                        legs += await execute(p, client, follow)
                status = "ok" if legs else "empty"
                if not legs:
                    note = f"no service found to {', '.join(d.city for d in dests)}"
            except ProviderError as e:
                status, note = "error", f"{type(e).__name__}: {e}"
            finally:
                await client.aclose()
            cheapest = min(legs, key=lambda leg: leg.price_eur, default=None)
            results.append(Result(name, status, client.health.requests, len(legs), cheapest,
                                  time.monotonic() - t0, note))  # fmt: skip
    finally:
        con.close()
    return results


def report(results: list[Result]) -> str:
    lines = []
    for r in results:
        line = f"{r.operator:<11} {r.status:<6} {r.requests:>2} requests {r.seconds:5.1f} s  {r.legs:>3} legs"
        if r.cheapest:
            c = r.cheapest
            line += (f"  cheapest {c.direction} {c.from_hub} → {c.to_hub} {c.departure:%a %d %b %H:%M} "
                     f"€{c.price_eur}{' (from)' if c.price_kind == 'from' else ''}")  # fmt: skip
        if r.note:
            line += f"  {r.note}"
        lines.append(line)
    return "\n".join(lines)


def run(db_path: Path, city: str, operators: list[str]) -> list[Result]:
    return asyncio.run(check(db_path, city, operators))
