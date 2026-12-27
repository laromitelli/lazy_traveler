"""The search (docs/SEARCH.md, P3 steps 2-10): destinations, distance filter, plan within the budget,
fetch in parallel through the cache, follow-ups, pairing, ranking. Yields a snapshot after every answer."""

import asyncio
import logging
import sqlite3
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lazy_traveler.config import Settings
from lazy_traveler.db import connect
from lazy_traveler.providers import all_providers, execute
from lazy_traveler.providers.base import (
    Blocked,
    Destination,
    FormatChanged,
    Leg,
    Provider,
    ProviderError,
    Request,
    TripQuery,
)
from lazy_traveler.providers.http import OperatorClient
from lazy_traveler.providers.places import by_size, city_size, destinations, origin_stops
from lazy_traveler.search.cache import PriceCache
from lazy_traveler.search.models import OperatorStatus, SearchInput, Trip
from lazy_traveler.search.pairing import CityInfo, options, pair, ranked

log = logging.getLogger(__name__)

DISPLAY = {"ryanair": "Ryanair", "easyjet": "easyJet", "wizzair": "Wizz Air", "flixbus": "FlixBus",
           "trenitalia": "Trenitalia"}  # fmt: skip
CAP_COUNTS_REQUESTS = {"easyjet"}  # its cap is on routes, not destinations


@dataclass
class Snapshot:
    trips: list[Trip]  # ranked, at most max_results_cap; the page shows max_results at a time
    statuses: list[OperatorStatus]
    final: bool = False
    seconds: float = 0.0
    requests: int = 0
    destinations: int = 0  # destination cities planned, over all operators
    busy: bool = False  # refused: max_concurrent_searches were already running


@dataclass
class Budget:
    """At most `max_requests` per search (P4). A Trenitalia request may page, so it costs its pages."""

    max_requests: int
    used: int = 0

    def take(self, cost: int) -> bool:
        if self.used + cost > self.max_requests:
            return False
        self.used += cost
        return True


@dataclass
class Plan:
    operator: str
    trip: TripQuery
    destinations: list[Destination]
    requests: list[Request]
    status: OperatorStatus


class Searcher:
    """Long-lived: one per app. Holds the operator clients (shared breakers and rate limits), the price
    cache and the limit on searches running at once."""

    def __init__(self, settings: Settings, providers: dict[str, Provider] | None = None,
                 clients: dict[str, OperatorClient] | None = None, cache: PriceCache | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
        self.settings = settings
        self.providers = providers or {k: v for k, v in all_providers().items() if k in settings.operators}
        self.clients = clients or {
            name: OperatorClient(name, p.limits, rate=settings.rate_per_operator)
            for name, p in self.providers.items()
        }
        self.cache = cache or PriceCache(
            settings.cache_fresh_s, settings.cache_stale_s, settings.cache_empty_s
        )
        self.clock = clock
        self.running = asyncio.Semaphore(settings.max_concurrent_searches)

    async def aclose(self) -> None:
        for c in self.clients.values():
            await c.aclose()

    @property
    def db_path(self) -> Path:
        return self.settings.db_path

    # --- planning -------------------------------------------------------------------------------------

    def plans(self, con: sqlite3.Connection, s: SearchInput) -> tuple[list[Plan], dict[str, CityInfo]]:
        cities: dict[str, CityInfo] = {}
        plans = []
        size = city_size(con)
        for name, p in self.providers.items():
            if not (p.types & s.types):
                continue
            status = OperatorStatus(name)
            stops = origin_stops(con, name, s.origin)
            if not stops:
                continue  # this operator doesn't serve the starting city
            dests = destinations(con, name, s.origin, max_age_days=self.settings.route_max_age_days,
                                 min_km=0 if s.dest else s.min_km)  # fmt: skip
            if s.dest:
                dests = [d for d in dests if d.city == s.dest]
                if not dests:
                    continue  # this operator has no direct route there
            dests = by_size(dests, size)  # biggest cities first: they have the busy, cheap routes
            cap = self.settings.destination_cap(name)
            if cap is not None and name not in CAP_COUNTS_REQUESTS:
                dests = dests[:cap]
            trip = TripQuery(s.origin, stops, s.out_date, s.back_date, s.out_hours, s.back_hours)
            reqs = p.plan(trip, dests)
            if cap is not None and name in CAP_COUNTS_REQUESTS:
                reqs = reqs[:cap]
                planned = {c for r in reqs for c in r.cities}
                dests = [d for d in dests if d.city in planned]
            status.destinations = len(dests)
            plans.append(Plan(name, trip, dests, reqs, status))
            for d in dests:
                cities.setdefault(d.city, CityInfo("", "", d.distance_km))
        if cities:
            marks = ",".join("?" * len(cities))
            for r in con.execute(
                f"SELECT id, name_en, country FROM city WHERE id IN ({marks})", list(cities)
            ):
                cities[r["id"]] = CityInfo(r["name_en"], r["country"], cities[r["id"]].distance_km)
        return plans, cities

    # --- running --------------------------------------------------------------------------------------

    async def search(self, s: SearchInput) -> AsyncIterator[Snapshot]:
        if self.running.locked():  # all slots taken: answer "busy" at once rather than queue without limit
            yield Snapshot([], [], final=True, busy=True)
            return
        async with self.running:
            async for snap in self._search(s):
                yield snap

    async def _search(self, s: SearchInput) -> AsyncIterator[Snapshot]:
        t0 = self.clock()
        deadline = t0 + self.settings.search_deadline_s
        con = connect(self.db_path)
        try:
            plans, cities = self.plans(con, s)
        finally:
            con.close()
        budget = Budget(self.settings.search_max_requests)
        legs_by_key: dict[str, list[Leg]] = {}
        seen: set[str] = set()
        tasks: dict[asyncio.Task[None], Plan] = {}

        def spawn(plan: Plan, work: Coroutine[Any, Any, None]) -> None:
            tasks[asyncio.ensure_future(work)] = plan

        def start(plan: Plan, req: Request) -> None:
            if req.key in seen or (s.one_way and req.direction == "back"):
                return  # repeated, or a return on a one-way search
            seen.add(req.key)
            spawn(plan, self._one(plan, req, budget, legs_by_key, start, spawn))

        for plan in plans:
            if reason := self.clients[plan.operator].available():
                plan.status.state = {"blocked": "blocked", "paused": "unavailable"}.get(reason, "disabled")
                plan.status.skipped = len(plan.requests)
                continue
            for req in plan.requests:
                start(plan, req)

        statuses = [p.status for p in plans]
        try:
            while tasks:
                left = deadline - self.clock()
                if left <= 0:
                    break
                done, _ = await asyncio.wait(list(tasks), timeout=left, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    del tasks[t]
                if done:  # also when only the progress moved: the page shows it
                    now = self._trips(legs_by_key, s, cities)
                    yield Snapshot(
                        now,
                        statuses,
                        seconds=self.clock() - t0,
                        requests=budget.used,
                        destinations=len(cities),
                    )
        finally:
            for t, plan in tasks.items():  # time limit: give up on what's left
                t.cancel()
                if plan.status.state == "ok":
                    plan.status.state = "time_limit"
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        for p in plans:
            finish(p.status, self.clients[p.operator])
        final = self._trips(legs_by_key, s, cities)
        yield Snapshot(
            final,
            statuses,
            final=True,
            seconds=self.clock() - t0,
            requests=budget.used,
            destinations=len(cities),
        )

    def _trips(
        self, legs_by_key: dict[str, list[Leg]], s: SearchInput, cities: dict[str, CityInfo]
    ) -> list[Trip]:
        legs = [x for ls in legs_by_key.values() for x in ls]
        gap = self.settings.same_day_gap_min
        limit = self.settings.max_results_cap  # all of them, up to the cap: "Show more" pages through
        if s.dest:
            return options(legs, s, s.dest, cities[s.dest], gap, limit) if s.dest in cities else []
        return ranked(pair(legs, s, cities, gap).values(), limit)

    async def _one(self, plan: Plan, req: Request, budget: Budget, legs_by_key: dict[str, list[Leg]],
                   start: Callable[[Plan, Request], None],
                   spawn: Callable[[Plan, Coroutine[Any, Any, None]], None]) -> None:  # fmt: skip
        p, client, st = self.providers[plan.operator], self.clients[plan.operator], plan.status
        hit = self.cache.get(req.key)
        if hit is not None:
            st.cached += 1
            legs = hit.legs
            if hit.stale and budget.take(p.limits.max_pages):
                # shown at once; the refreshed answer replaces it if it comes in time
                spawn(plan, self._refresh(plan, req, legs_by_key))
        else:
            if not budget.take(p.limits.max_pages):
                st.skipped += 1
                if st.state == "ok":
                    st.state = "budget"
                return
            st.requests += 1
            try:
                legs = await self.cache.fetch(req.key, lambda: execute(p, client, req))
            except ProviderError as e:
                st.failed += 1
                st.error = f"{type(e).__name__}: {e}"
                if isinstance(e, Blocked):
                    st.state = "blocked"
                elif isinstance(e, FormatChanged):
                    st.state = "disabled"
                log.info("%s request failed: %s", plan.operator, e)
                return
        legs_by_key[req.key] = legs
        if req.direction in ("out", "both"):
            st.checked.update(req.cities)
        for f in p.follow_up(plan.trip, req, legs):
            start(plan, f)

    async def _refresh(self, plan: Plan, req: Request, legs_by_key: dict[str, list[Leg]]) -> None:
        p, client = self.providers[plan.operator], self.clients[plan.operator]
        try:
            legs_by_key[req.key] = await self.cache.fetch(req.key, lambda: execute(p, client, req))
        except ProviderError as e:
            log.info("%s background refresh failed: %s", plan.operator, e)


def finish(st: OperatorStatus, client: OperatorClient) -> None:
    """The final state for the line under the results."""
    answered = st.requests + st.cached - st.failed
    if client.health.disabled:
        st.state = "disabled"
    elif st.state == "blocked" and answered > 0:
        st.state = "partial"
    elif st.failed and answered <= 0:
        st.state = "unavailable" if st.state not in ("blocked", "disabled") else st.state
    elif st.failed and st.state == "ok":
        st.state = "partial"


def display(operator: str) -> str:
    return DISPLAY.get(operator, operator)
