import asyncio

import httpx
import pytest

from lazy_traveler.providers.base import Blocked, FormatChanged, Limits, Timeout, Unavailable
from lazy_traveler.providers.http import BREAKER_FIRST_S, BREAKER_MAX_S, OperatorClient, TokenBucket
from tests.providers.replay import ReplayTransport

URL = "https://api.example.test/fares"


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class Sequence(httpx.AsyncBaseTransport):
    """Answers with the given responses in order (an exception is raised instead of answering)."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.answers, self.calls = list(answers), 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        a.request = request
        return a


def ok(body: bytes = b'{"ok": true}') -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": "application/json"})


def client(transport: httpx.AsyncBaseTransport, clock: Clock | None = None) -> OperatorClient:
    return OperatorClient(
        "test", Limits(), rate=1000, transport=transport, clock=clock or Clock(), retry_after_s=0
    )


async def test_one_retry_after_5xx_then_success() -> None:
    t = Sequence(httpx.Response(503), ok())
    c = client(t)
    assert await c.get_json(URL) == {"ok": True}
    assert t.calls == 2 and c.health.requests == 2 and c.health.last_success


async def test_5xx_twice_is_unavailable() -> None:
    t = Sequence(httpx.Response(502), httpx.Response(500))
    with pytest.raises(Unavailable) as e:
        await client(t).get_json(URL)
    assert e.value.operator == "test" and t.calls == 2


async def test_timeout_twice_is_a_timeout() -> None:
    t = Sequence(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"))
    with pytest.raises(Timeout):
        await client(t).get_json(URL)


async def test_429_is_blocked_without_retry_and_opens_the_breaker() -> None:
    clock = Clock()
    t = Sequence(httpx.Response(429), ok(), ok())
    c = client(t, clock)
    with pytest.raises(Blocked):
        await c.get_json(URL)
    assert t.calls == 1 and c.available() == "blocked"
    with pytest.raises(Blocked):  # nothing is sent while blocked
        await c.get_json(URL)
    assert t.calls == 1
    clock.t += BREAKER_FIRST_S + 1
    assert await c.get_json(URL) == {"ok": True}


async def test_breaker_doubles_up_to_two_hours() -> None:
    clock = Clock()
    c = client(Sequence(*[httpx.Response(403) for _ in range(6)]), clock)
    lengths = []
    for _ in range(5):
        with pytest.raises(Blocked):
            await c.get_json(URL)
        lengths.append(c.health.block_seconds)
        clock.t = c.health.blocked_until + 1
    assert lengths == [900, 1800, 3600, BREAKER_MAX_S, BREAKER_MAX_S]


async def test_html_challenge_page_is_blocked() -> None:
    page = httpx.Response(
        200, content=b"<html>Please complete the CAPTCHA</html>", headers={"content-type": "text/html"}
    )
    c = client(Sequence(page))
    with pytest.raises(Blocked):
        await c.get_json(URL, headers={"Accept": "application/json"})
    assert c.health.state(c.clock()) == "blocked"


async def test_html_instead_of_json_is_blocked() -> None:
    page = httpx.Response(200, content=b"<html>hello</html>", headers={"content-type": "text/html"})
    with pytest.raises(Blocked):
        await client(Sequence(page)).get_json(URL)


async def test_garbage_json_is_a_format_change_and_disables() -> None:
    bad = httpx.Response(200, content=b"{not json", headers={"content-type": "application/json"})
    c = client(Sequence(bad))
    with pytest.raises(FormatChanged):
        await c.get_json(URL)
    assert c.health.state(c.clock()) == "disabled"


async def test_other_4xx_is_unavailable_without_retry() -> None:
    t = Sequence(httpx.Response(404))
    with pytest.raises(Unavailable):
        await client(t).get_json(URL)
    assert t.calls == 1


async def test_accepted_status_is_returned() -> None:
    t = ReplayTransport()
    t.add("POST", "fares", status=400, body=b'{"type": "ERROR"}', content_type="application/json")
    status, data = await client(t).post_json(URL, {}, accept=frozenset({400}))
    assert (status, data) == (400, {"type": "ERROR"})


async def test_token_bucket_limits_the_rate() -> None:
    loop = asyncio.get_running_loop()
    bucket = TokenBucket(rate=20, clock=loop.time)
    start = loop.time()
    for _ in range(30):  # 20 at once, then 10 more at 20 a second
        await bucket.take()
    assert 0.4 <= loop.time() - start < 1.0


async def test_concurrency_is_limited() -> None:
    running = peak = 0

    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1
            return ok()

    c = OperatorClient("test", Limits(concurrency=2), rate=1000, transport=Slow())
    await asyncio.gather(*(c.get_json(URL) for _ in range(8)))
    assert peak == 2


async def test_five_failures_in_a_row_pause_the_operator() -> None:
    from lazy_traveler.providers.http import PAUSE_S

    clock = Clock()
    t = Sequence(*[httpx.Response(503) for _ in range(10)], ok())
    c = client(t, clock)
    for _ in range(5):
        with pytest.raises(Unavailable):
            await c.get_json(URL)
    assert t.calls == 10 and c.available() == "paused"
    with pytest.raises(Unavailable):  # nothing sent while paused
        await c.get_json(URL)
    assert t.calls == 10
    clock.t += PAUSE_S + 1
    assert await c.get_json(URL) == {"ok": True}
