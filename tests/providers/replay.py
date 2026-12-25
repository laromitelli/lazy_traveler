"""Replay saved operator responses through httpx, so adapter tests never touch the network (Q3).

    transport = ReplayTransport()
    transport.add("GET", r"/routes/en/airport/BGY$", "ryanair/routes_BGY.json")
    async with httpx.AsyncClient(transport=transport) as client: ...

Any request without a matching rule fails the test, so a changed URL is noticed at once.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fixture_json(name: str) -> object:
    return json.loads(fixture(name))


@dataclass
class Rule:
    method: str
    pattern: re.Pattern[str]
    status: int
    body: bytes
    content_type: str
    hits: int = 0


@dataclass
class ReplayTransport(httpx.AsyncBaseTransport):
    rules: list[Rule] = field(default_factory=list)
    requests: list[httpx.Request] = field(default_factory=list)

    def add(
        self,
        method: str,
        url_pattern: str,
        fixture_name: str | None = None,
        *,
        status: int = 200,
        body: bytes | None = None,
        content_type: str | None = None,
    ) -> None:
        """Answer requests matching `url_pattern` (a regex searched in the full URL) with a fixture
        file or a literal body. Use status=429 or 403 to test blocking, and a body of b"<html>"
        to test a changed format."""
        if body is None:
            body = fixture(fixture_name) if fixture_name else b""
        if content_type is None:
            content_type = (
                "application/json" if fixture_name and fixture_name.endswith(".json") else "text/html"
            )
        self.rules.append(Rule(method.upper(), re.compile(url_pattern), status, body, content_type))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        for rule in self.rules:
            if rule.method == request.method and rule.pattern.search(url):
                rule.hits += 1
                return httpx.Response(
                    rule.status,
                    content=rule.body,
                    headers={"content-type": rule.content_type},
                    request=request,
                )
        raise AssertionError(f"no replay rule for {request.method} {url}")
