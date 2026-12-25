"""The route refresh job (docs/ROUTE_NETWORK.md, N3).

Airlines and FlixBus: the whole network in one run, monthly. Trenitalia: a batch of city pairs per night,
never-probed and oldest first, big cities before small ones. The first pass can use bigger batches
(`first_pass`), so the network is complete in a night or two; after that 200 a night re-checks every pair
about monthly. A failed or partial run writes nothing.
"""

import asyncio
import sqlite3
from dataclasses import dataclass
from datetime import date

import httpx

from lazy_traveler.net import async_client
from lazy_traveler.routes import sources
from lazy_traveler.routes.fetch import Fetcher, FormatChanged
from lazy_traveler.routes.store import (
    PARTIAL_BELOW,
    CityMatcher,
    Found,
    Index,
    Run,
    active_routes,
    judge,
    now,
    record,
    write_routes,
)

NETWORK_OPERATORS = ("ryanair", "wizzair", "easyjet", "flixbus")
TRENITALIA_PAIRS = 200
TRENITALIA_MAX_FAILED = 0.2  # more failed pairs than this in a batch = failed run


@dataclass
class Options:
    transport: httpx.AsyncBaseTransport | None = None
    backoff_s: float = 2.0
    today: date | None = None


async def refresh_network(con: sqlite3.Connection, operator: str, opts: Options) -> Run:
    today = opts.today or date.today()
    run = Run(operator, now())
    idx = Index(con)
    unknown = sources.Unknown()
    match = CityMatcher(con, operator)
    async with async_client(opts.transport) as client:
        f = Fetcher(client, backoff_s=opts.backoff_s)
        try:
            if operator == "ryanair":
                found = await sources.ryanair(f, idx, unknown)
            elif operator == "wizzair":
                found = await sources.wizzair(f, idx, unknown)
            elif operator == "easyjet":
                found = await sources.easyjet(f, idx, unknown)
            elif operator == "flixbus":
                found = await sources.flixbus(f, idx, match)
            else:
                raise ValueError(f"unknown operator {operator}")
        except FormatChanged as e:
            found, f.errors = [], [*f.errors, f"format changed: {e}"]
    run.requests, run.routes_found = f.requests, len(found)
    judge(run, f.errors, len(found), active_routes(con, operator, today))
    if run.status == "ok":
        write_routes(con, found, today, list(match.new.values()))
        run.note = "; ".join(
            filter(None, [f"{new} new cities" if (new := match.new_city_count()) else "", unknown.note()])
        )
    record(con, run)
    return run


def city_size(con: sqlite3.Connection) -> dict[str, int]:
    """A stand-in for city size: direct routes from the city by any operator (Milan and Rome have
    hundreds, a small capoluogo a handful)."""
    return dict(con.execute("SELECT from_city, count(*) FROM route GROUP BY from_city").fetchall())


def pairs_to_probe(
    con: sqlite3.Connection, idx: Index, limit: int, city: str | None = None
) -> list[sqlite3.Row]:
    """Never-probed pairs first, then the least recently probed; within that, pairs of two big cities first
    (the smaller city of the pair decides). `city` keeps only that city's pairs."""
    cities = sorted({c for _, c in idx.origin_codes("trenitalia")})
    con.executemany(
        "INSERT OR IGNORE INTO trenitalia_probe (city_a, city_b) VALUES (?, ?)",
        [(a, b) for i, a in enumerate(cities) for b in cities[i + 1 :]],
    )
    con.commit()
    size = city_size(con)
    rows = con.execute("SELECT * FROM trenitalia_probe").fetchall()
    if city:
        rows = [r for r in rows if city in (r["city_a"], r["city_b"])]

    def key(r: sqlite3.Row) -> tuple[bool, str, int, int, str, str]:
        a, b = size.get(r["city_a"], 0), size.get(r["city_b"], 0)
        return (
            r["last_probed"] is not None,
            r["last_probed"] or "",
            -min(a, b),
            -max(a, b),
            r["city_a"],
            r["city_b"],
        )

    return sorted(rows, key=key)[:limit]


def unprobed(con: sqlite3.Connection) -> int:
    return int(con.execute("SELECT count(*) FROM trenitalia_probe WHERE last_probed IS NULL").fetchone()[0])


async def refresh_trenitalia(con: sqlite3.Connection, opts: Options, pairs: int = TRENITALIA_PAIRS,
                             city: str | None = None, first_pass: int | None = None) -> Run:  # fmt: skip
    """Probe the `pairs` least recently probed pairs of starting cities (`first_pass` pairs while some pair
    was never probed; only `city`'s pairs if given). One direction is probed; both are stored. Pairs whose
    requests failed are left for the next batch."""
    today = opts.today or date.today()
    day = sources.probe_day(today)
    run = Run("trenitalia", now())
    idx = Index(con)
    codes: dict[str, list[str]] = {}
    for code, c in idx.origin_codes("trenitalia"):
        codes.setdefault(c, []).append(code)
    pairs_to_probe(con, idx, 0)  # make sure every pair is listed before counting the unprobed ones
    if first_pass and unprobed(con):
        pairs = max(pairs, first_pass)
    batch = pairs_to_probe(con, idx, pairs, city)

    async with async_client(opts.transport) as client:
        f = Fetcher(client, backoff_s=opts.backoff_s)

        async def one(p: sqlite3.Row) -> tuple[sqlite3.Row, list[tuple[str, str]] | None]:
            found = []
            for ca in codes.get(p["city_a"], []):
                for cb in codes.get(p["city_b"], []):
                    ok = await sources.trenitalia_direct(f, ca, cb, day)
                    if ok is None:
                        return p, None
                    if ok:
                        found.append((ca, cb))
            return p, found

        try:
            results = await asyncio.gather(*(one(p) for p in batch))
        except FormatChanged as e:
            run.status, run.note, run.requests = "failed", f"format changed: {e}", f.requests
            record(con, run)
            return run

    run.requests = f.requests
    done = [(p, found) for p, found in results if found is not None]
    failed = len(results) - len(done)
    was_direct = sum(1 for p, _ in done if p["direct"])
    now_direct = sum(1 for p, found in done if found and p["direct"])
    routes = [
        Found("trenitalia", x, y, cx, cy, "train")
        for p, found in done
        for ca, cb in found or []
        for x, y, cx, cy in ((ca, cb, p["city_a"], p["city_b"]), (cb, ca, p["city_b"], p["city_a"]))
    ]
    run.routes_found = len(routes)
    if batch and failed > TRENITALIA_MAX_FAILED * len(batch):
        run.status = "failed"
        run.note = f"{failed} of {len(batch)} pairs failed, e.g. {f.errors[0] if f.errors else '?'}"
    elif was_direct >= 10 and now_direct < PARTIAL_BELOW * was_direct:
        run.status = "partial"
        run.note = f"{now_direct} of {was_direct} pairs with a direct train before still have one"
    if run.status == "ok":
        write_routes(con, routes, today)
        with con:
            con.executemany(
                "UPDATE trenitalia_probe SET last_probed = ?, direct = ? WHERE city_a = ? AND city_b = ?",
                [(today.isoformat(), int(bool(found)), p["city_a"], p["city_b"]) for p, found in done],
            )
        direct = sum(1 for _, found in done if found)
        run.note = f"{len(done)} pairs probed for {day}, {direct} direct" + (
            f"; {failed} failed, retried next batch" if failed else ""
        )
    record(con, run)
    return run


async def refresh(
    con: sqlite3.Connection,
    operators: list[str],
    opts: Options,
    pairs: int = TRENITALIA_PAIRS,
    city: str | None = None,
    first_pass: int | None = None,
) -> list[Run]:
    runs = []
    for op in operators:
        if op == "trenitalia":
            runs.append(await refresh_trenitalia(con, opts, pairs, city, first_pass))
        else:
            runs.append(await refresh_network(con, op, opts))
    return runs
