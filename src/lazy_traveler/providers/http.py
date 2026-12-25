"""The HTTP client every adapter goes through (P4, P6): per-operator concurrency and timeout, a shared
rate limit, one retry, error mapping and a circuit breaker. One OperatorClient per operator per process,
shared by all searches."""

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from lazy_traveler.net import HEADERS
from lazy_traveler.providers.base import Blocked, FormatChanged, Limits, ProviderError, Timeout, Unavailable

log = logging.getLogger(__name__)

RETRY_AFTER_S = 2.0  # one retry after a timeout or 5xx (P4)
BREAKER_FIRST_S = 15 * 60  # blocked: stop for 15 min ...
BREAKER_MAX_S = 2 * 60 * 60  # ... doubling up to 2 hours (P6)
FAILURES_IN_A_ROW = 5  # timeouts or 5xx in a row ...
PAUSE_S = 120  # ... pause the operator this long (no doubling): a struggling server gets a rest
CHALLENGE_WORDS = ("captcha", "challenge", "access denied", "are you a robot", "kpsdk")


class TokenBucket:
    """At most `rate` requests a second, with a burst of the same size."""

    def __init__(self, rate: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.rate, self.clock = rate, clock
        self.tokens, self.updated = rate, clock()
        self._lock = asyncio.Lock()

    async def take(self) -> None:
        async with self._lock:
            while True:
                now = self.clock()
                self.tokens = min(self.rate, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                await asyncio.sleep((1 - self.tokens) / self.rate)


@dataclass
class Health:
    """Per operator, in memory, for the status line and the status page (P6)."""

    last_success: float | None = None
    last_error: str | None = None
    blocked_until: float = 0.0
    block_seconds: float = 0.0  # length of the last block, for the doubling
    disabled: str | None = None  # set on FormatChanged, until restart (needs a code change)
    requests: int = 0
    failures_in_a_row: int = 0
    paused_until: float = 0.0

    def state(self, now: float) -> str:
        if self.disabled:
            return "disabled"
        if now < self.blocked_until:
            return "blocked"
        return "paused" if now < self.paused_until else "ok"


@dataclass
class OperatorClient:
    operator: str
    limits: Limits
    rate: float = 5.0
    transport: httpx.AsyncBaseTransport | None = None
    clock: Callable[[], float] = time.monotonic
    retry_after_s: float = RETRY_AFTER_S
    health: Health = field(default_factory=Health)

    def __post_init__(self) -> None:
        self._sem = asyncio.Semaphore(self.limits.concurrency)
        self._bucket = TokenBucket(self.rate, self.clock)
        self._client = httpx.AsyncClient(headers=HEADERS, timeout=self.limits.timeout_s, follow_redirects=True,
                                         transport=self.transport)  # fmt: skip

    async def aclose(self) -> None:
        await self._client.aclose()

    def available(self) -> str | None:
        """None if requests may be sent, else the reason."""
        if self.health.disabled:
            return f"disabled: {self.health.disabled}"
        if self.clock() < self.health.blocked_until:
            return "blocked"
        if self.clock() < self.health.paused_until:
            return "paused"
        return None

    # --- the three request shapes adapters need ---------------------------------------------------------

    async def get_json(self, url: str, *, params: Mapping[str, Any] | None = None,
                       headers: Mapping[str, str] | None = None) -> Any:  # fmt: skip
        r = await self._send("GET", url, params=params, headers=headers)
        return self._json(r)

    async def post_json(self, url: str, body: Any, *, headers: Mapping[str, str] | None = None,
                        accept: frozenset[int] = frozenset()) -> tuple[int, Any]:  # fmt: skip
        r = await self._send("POST", url, json=body, headers=headers, accept=accept)
        return r.status_code, self._json(r)

    async def get_text(self, url: str, *, headers: Mapping[str, str] | None = None) -> str:
        r = await self._send("GET", url, headers=headers)
        return r.text

    # --- internals ----------------------------------------------------------------------------------

    async def _send(self, method: str, url: str, *, accept: frozenset[int] = frozenset(),
                    **kw: Any) -> httpx.Response:  # fmt: skip
        if reason := self.available():
            err: ProviderError = (
                Unavailable(f"{self.operator} {reason}")
                if reason == "paused"
                else Blocked(f"{self.operator} {reason}")
            )
            raise self._tag(err)
        try:
            for attempt in (1, 2):
                async with self._sem:
                    await self._bucket.take()
                    self.health.requests += 1
                    try:
                        r = await self._client.request(method, url, **kw)
                    except httpx.TimeoutException as e:
                        err = Timeout(f"{method} {url}: timeout")
                        cause: Exception = e
                    except httpx.HTTPError as e:
                        err, cause = Unavailable(f"{method} {url}: {type(e).__name__}"), e
                    else:
                        if r.is_success or r.status_code in accept:
                            self._check_challenge(r)
                            self.health.last_success = self.clock()
                            self.health.failures_in_a_row = 0
                            return r
                        if r.status_code in (403, 429):
                            raise Blocked(f"{method} {url}: HTTP {r.status_code}")
                        if r.status_code < 500:
                            raise Unavailable(f"{method} {url}: HTTP {r.status_code}")
                        err, cause = Unavailable(f"{method} {url}: HTTP {r.status_code}"), ProviderError()
                if attempt == 1:
                    await asyncio.sleep(self.retry_after_s)
            raise err from cause
        except Blocked as e:
            self._open_breaker(str(e))
            raise self._tag(e) from None
        except FormatChanged as e:
            self._disable(str(e))
            raise self._tag(e) from None
        except ProviderError as e:
            self.health.last_error = str(e)
            self.health.failures_in_a_row += 1
            if self.health.failures_in_a_row >= FAILURES_IN_A_ROW:
                self.health.paused_until = self.clock() + PAUSE_S
                self.health.failures_in_a_row = 0
                log.warning("%s paused for %d s after %d failures: %s", self.operator, PAUSE_S,
                            FAILURES_IN_A_ROW, e)  # fmt: skip
            raise self._tag(e) from None

    def _check_challenge(self, r: httpx.Response) -> None:
        if "html" in r.headers.get("content-type", "") and "json" in r.request.headers.get("accept", ""):
            head = r.text[:4000].lower()
            if any(w in head for w in CHALLENGE_WORDS):
                raise Blocked(f"{r.request.method} {r.request.url}: challenge page")

    def _json(self, r: httpx.Response) -> Any:
        try:
            return r.json()
        except ValueError:
            if "html" in r.headers.get("content-type", ""):
                # an HTML page instead of JSON is almost always a block page
                self._open_breaker(f"{r.request.url}: HTML instead of JSON")
                raise self._tag(Blocked(f"{r.request.url}: HTML instead of JSON")) from None
            self._disable(f"{r.request.url}: not JSON")
            raise self._tag(FormatChanged(f"{r.request.url}: not JSON")) from None

    def _open_breaker(self, why: str) -> None:
        now = self.clock()
        if now < self.health.blocked_until:
            return
        self.health.block_seconds = min(BREAKER_MAX_S, self.health.block_seconds * 2 or BREAKER_FIRST_S)
        self.health.blocked_until = now + self.health.block_seconds
        self.health.last_error = why
        log.warning("%s blocked for %d min: %s", self.operator, self.health.block_seconds // 60, why)

    def _disable(self, why: str) -> None:
        self.health.disabled = self.health.last_error = why
        log.error("%s disabled until fixed: %s", self.operator, why)

    def parse_failed(self, e: FormatChanged) -> FormatChanged:
        """Adapters report a parse failure here, so the operator is disabled like any format change."""
        self._disable(str(e))
        return self._tag(e)

    def _tag[E: ProviderError](self, e: E) -> E:
        e.operator = self.operator
        return e
