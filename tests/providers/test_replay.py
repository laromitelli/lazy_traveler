import httpx
import pytest

from tests.providers.replay import FIXTURES, ReplayTransport, fixture_json

OPERATORS = ["ryanair", "easyjet", "wizzair", "flixbus", "trenitalia", "italo"]


@pytest.mark.parametrize("operator", OPERATORS)
def test_every_operator_has_parseable_fixtures(operator: str) -> None:
    files = sorted((FIXTURES / operator).glob("*.json"))
    assert files, f"no fixtures for {operator}"
    for f in files:
        assert fixture_json(f"{operator}/{f.name}") is not None


async def test_replay_returns_fixture_and_records_request() -> None:
    t = ReplayTransport()
    t.add("GET", r"/routes/en/airport/BGY$", "ryanair/routes_BGY.json")
    async with httpx.AsyncClient(transport=t) as client:
        r = await client.get("https://www.ryanair.com/api/views/locate/searchWidget/routes/en/airport/BGY")
    routes = r.json()
    assert r.status_code == 200
    assert len(routes) == 110
    assert routes[0]["arrivalAirport"]["code"] == "AAR"
    assert len(t.requests) == 1 and t.rules[0].hits == 1


async def test_replay_can_simulate_a_block() -> None:
    t = ReplayTransport()
    t.add("POST", r"/search/search", status=429, body=b"")
    async with httpx.AsyncClient(transport=t) as client:
        r = await client.post("https://be.wizzair.com/29.33.0/Api/search/search", json={})
    assert r.status_code == 429


async def test_unknown_request_fails_loudly() -> None:
    t = ReplayTransport()
    async with httpx.AsyncClient(transport=t) as client:
        with pytest.raises(AssertionError, match="no replay rule"):
            await client.get("https://example.invalid/")
