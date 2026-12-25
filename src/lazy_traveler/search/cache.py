"""In-memory price cache (P5): fresh / stale / old, longer life for "no service", and identical requests
in flight sent once. In memory, not SQLite: the Pi's SD card is slow on small synced writes (INFRA)."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from lazy_traveler.providers.base import Leg


@dataclass(frozen=True)
class Entry:
    legs: list[Leg]
    fetched: float  # monotonic time


@dataclass(frozen=True)
class Hit:
    legs: list[Leg]
    age_s: float
    stale: bool


class PriceCache:
    def __init__(self, fresh_s: float = 900, stale_s: float = 3600, empty_s: float = 21600,
                 clock: Callable[[], float] = time.monotonic, max_entries: int = 50_000) -> None:  # fmt: skip
        self.fresh_s, self.stale_s, self.empty_s = fresh_s, stale_s, empty_s
        self.clock, self.max_entries = clock, max_entries
        self._entries: dict[str, Entry] = {}
        self._flight: dict[str, asyncio.Future[list[Leg]]] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, key: str) -> Hit | None:
        """A usable entry: fresh, or stale (the caller shows it and refreshes). None if missing or old."""
        e = self._entries.get(key)
        if e is None:
            return None
        age = self.clock() - e.fetched
        if not e.legs:  # no service that day: kept longer, never stale
            return Hit([], age, False) if age < self.empty_s else None
        if age < self.fresh_s:
            return Hit(e.legs, age, False)
        if age < self.stale_s:
            return Hit(e.legs, age, True)
        return None

    def put(self, key: str, legs: list[Leg]) -> None:
        if len(self._entries) >= self.max_entries:
            self.purge()
            if len(self._entries) >= self.max_entries:  # still full: drop the oldest tenth
                for k in sorted(self._entries, key=lambda k: self._entries[k].fetched)[
                    : self.max_entries // 10
                ]:
                    del self._entries[k]
        self._entries[key] = Entry(list(legs), self.clock())

    def purge(self) -> int:
        """Delete old entries (the hourly clean-up). Returns how many."""
        now = self.clock()
        old = [k for k, e in self._entries.items()
               if now - e.fetched >= (self.empty_s if not e.legs else self.stale_s)]  # fmt: skip
        for k in old:
            del self._entries[k]
        return len(old)

    async def fetch(self, key: str, send: Callable[[], Awaitable[list[Leg]]]) -> list[Leg]:
        """Send once per key at a time: other callers wait for the same answer. The request runs in its
        own task, so a search that gives up (time limit) doesn't cancel it for the others; the answer
        still lands in the cache."""
        task = self._flight.get(key)
        if task is None:
            task = asyncio.ensure_future(send())
            self._flight[key] = task

            def done(t: asyncio.Future[list[Leg]]) -> None:
                self._flight.pop(key, None)
                if not t.cancelled() and t.exception() is None:
                    self.put(key, t.result())

            task.add_done_callback(done)
        return await asyncio.shield(task)
