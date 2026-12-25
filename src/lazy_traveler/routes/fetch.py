"""A small polite HTTP helper for the refresh jobs: a few workers, retries on 429 and 5xx,
and a count of requests and failures for `route_refresh`."""

import asyncio
from dataclasses import dataclass, field
from typing import Any

import httpx

RETRY_STATUS = {429, 500, 502, 503, 504}


class FormatChanged(Exception):
    """The operator answered, but not in the shape we expect."""


@dataclass
class Fetcher:
    client: httpx.AsyncClient
    workers: int = 3
    retries: int = 2
    backoff_s: float = 2.0
    requests: int = 0
    errors: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._sem = asyncio.Semaphore(self.workers)

    async def fetch(
        self,
        method: str,
        url: str,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
        accept: frozenset[int] = frozenset(),
    ) -> httpx.Response | None:
        """The response if it is a 2xx or in `accept`, else None (and the failure is recorded)."""
        async with self._sem:
            for attempt in range(self.retries + 1):
                self.requests += 1
                try:
                    r = await self.client.request(method, url, json=json, headers=headers)
                except httpx.HTTPError as e:
                    problem = f"{type(e).__name__}"
                else:
                    if r.is_success or r.status_code in accept:
                        return r
                    problem = f"HTTP {r.status_code}"
                    if r.status_code not in RETRY_STATUS:
                        break
                if attempt < self.retries:
                    await asyncio.sleep(self.backoff_s * (attempt + 1))
            self.errors.append(f"{method} {url}: {problem}")
            return None

    async def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response | None:
        return await self.fetch("GET", url, headers=headers)

    async def post(self, url: str, body: Any, accept: frozenset[int] = frozenset()) -> httpx.Response | None:
        return await self.fetch("POST", url, json=body, accept=accept)


def json_of(r: httpx.Response) -> Any:
    try:
        return r.json()
    except ValueError as e:
        raise FormatChanged(f"{r.request.url}: not JSON") from e
