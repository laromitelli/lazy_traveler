"""Each adapter against the saved operator answers (fixtures), through the real OperatorClient."""

import json
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal

import pytest

from lazy_traveler.providers import execute
from lazy_traveler.providers.base import Destination, FormatChanged, Leg, Provider, Request, Stop, TripQuery
from lazy_traveler.providers.easyjet import EasyJet
from lazy_traveler.providers.flixbus import FlixBus
from lazy_traveler.providers.http import OperatorClient
from lazy_traveler.providers.ryanair import Ryanair
from lazy_traveler.providers.trenitalia import Trenitalia
from lazy_traveler.providers.wizzair import WizzAir
from tests.providers.replay import ReplayTransport

OUT, BACK = date(2027, 2, 14), date(2027, 2, 17)
ROME = "Europe/Rome"


def stop(code: str, name: str, city: str, tz: str = ROME, country: str = "IT") -> Stop:
    return Stop(code, name, city, tz, country)


MXP, BGY, LIN = (
    stop("MXP", "Milan Malpensa", "milan"),
    stop("BGY", "Milan Bergamo", "milan"),
    stop("LIN", "Milan Linate", "milan"),
)
BRI, NAP = stop("BRI", "Bari", "bari"), stop("NAP", "Naples", "naples")
STN = stop("STN", "London Stansted", "london", "Europe/London", "GB")
VLC, ALC = (
    stop("VLC", "Valencia", "valencia", "Europe/Madrid", "ES"),
    stop("ALC", "Alicante", "alicante", "Europe/Madrid", "ES"),
)
BUD = stop("BUD", "Budapest", "budapest", "Europe/Budapest", "HU")  # fmt: skip


async def run(provider: Provider, t: ReplayTransport, request: Request) -> list[Leg]:
    client = OperatorClient(provider.name, provider.limits, transport=t, retry_after_s=0)
    try:
        return await execute(provider, client, request)
    finally:
        await client.aclose()


@pytest.fixture
async def anyio_backend() -> AsyncIterator[str]:  # pragma: no cover - not used, keeps pytest-asyncio quiet
    yield "asyncio"


# --- Ryanair ---------------------------------------------------------------------------------------


def ryanair_trip() -> tuple[TripQuery, list[Destination]]:
    trip = TripQuery("milan", (BGY, MXP), OUT, BACK, out_hours=(8, 14))
    dests = [Destination("bari", (BRI,), 790), Destination("london", (STN,), 960),
             Destination("valencia", (VLC,), 1100), Destination("alicante", (ALC,), 1200)]  # fmt: skip
    return trip, dests


def test_ryanair_plans_one_outbound_per_home_airport_with_the_hours() -> None:
    trip, dests = ryanair_trip()
    reqs = Ryanair().plan(trip, dests)
    assert [r.key for r in reqs] == ["ryanair|BGY|*|2027-02-14|8-14", "ryanair|MXP|*|2027-02-14|8-14"]
    assert reqs[1].params["outboundDepartureTimeFrom"] == "08:00"
    assert reqs[1].params["outboundDepartureTimeTo"] == "14:00"
    assert "outboundDepartureTimeFrom" not in Ryanair.params(OUT, (0, 24))


async def test_ryanair_outbound_keeps_only_searched_destinations() -> None:
    trip, dests = ryanair_trip()
    req = Ryanair().plan(trip, dests)[1]
    t = ReplayTransport()
    t.add(
        "GET",
        r"oneWayFares\?.*departureAirportIataCode=MXP",
        "ryanair/fares_departureAirportIataCode-MXP_2027-02-14.json",
    )
    legs = await run(Ryanair(), t, req)
    assert {leg.to_city for leg in legs} == {"bari", "london", "valencia", "alicante"}  # not NAP, PMO, ...
    bari = next(leg for leg in legs if leg.to_city == "bari")
    assert (bari.service, bari.price_eur, bari.departure.isoformat()) == (
        "FR 6182",
        Decimal("14.99"),
        "2027-02-14T08:15:00+01:00",
    )
    assert bari.duration_min == 100 and bari.from_hub == "Milan Malpensa" and bari.price_kind == "exact"
    assert "originIata=MXP" in (bari.booking_url or "") and "destinationIata=BRI" in (bari.booking_url or "")
    london = next(leg for leg in legs if leg.to_city == "london")
    assert london.arrival is not None and london.arrival.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


async def test_ryanair_follow_up_asks_returns_per_country_and_home_airport() -> None:
    trip, dests = ryanair_trip()
    req = Ryanair().plan(trip, dests)[1]
    t = ReplayTransport()
    t.add(
        "GET", r"departureAirportIataCode=MXP", "ryanair/fares_departureAirportIataCode-MXP_2027-02-14.json"
    )
    legs = await run(Ryanair(), t, req)
    back = Ryanair().follow_up(trip, req, legs)
    assert [r.key for r in back] == [
        "ryanair|es|BGY|2027-02-17|0-24", "ryanair|es|MXP|2027-02-17|0-24",
        "ryanair|gb|BGY|2027-02-17|0-24", "ryanair|gb|MXP|2027-02-17|0-24",
        "ryanair|it|BGY|2027-02-17|0-24", "ryanair|it|MXP|2027-02-17|0-24",
    ]  # fmt: skip
    t2 = ReplayTransport()
    t2.add("GET", r"departureCountryCode=es&arrivalAirportIataCode=MXP",
           "ryanair/fares_departureCountryCode-es_arrivalAirportIataCode-MXP_2027-02-17.json")  # fmt: skip
    es = Request("ryanair", "k", "back", Ryanair.params(BACK, (0, 24), departureCountryCode="es",
                 arrivalAirportIataCode="MXP"), req.stops)  # fmt: skip
    legs = await run(Ryanair(), t2, es)
    assert sorted((leg.from_city, str(leg.price_eur)) for leg in legs) == [
        ("alicante", "16.99"),
        ("valencia", "14.99"),
    ]
    assert all(leg.direction == "back" and leg.to_city == "milan" for leg in legs)


async def test_ryanair_unexpected_shape_disables_the_operator() -> None:
    trip, dests = ryanair_trip()
    t = ReplayTransport()
    t.add("GET", r"oneWayFares", body=b'{"something": []}', content_type="application/json")
    client = OperatorClient("ryanair", Ryanair.limits, transport=t)
    with pytest.raises(FormatChanged):
        await execute(Ryanair(), client, Ryanair().plan(trip, dests)[0])
    assert client.health.disabled and client.available()
    await client.aclose()


# --- easyJet ---------------------------------------------------------------------------------------


def easyjet_trip() -> tuple[TripQuery, list[Destination]]:
    trip = TripQuery("milan", (MXP, LIN), OUT, BACK)
    return trip, [Destination("naples", (NAP,), 660, routes=(("MXP", "NAP"), ("LIN", "NAP")))]


async def test_easyjet_out_then_back_to_every_home_airport_with_the_route() -> None:
    trip, dests = easyjet_trip()
    reqs = EasyJet().plan(trip, dests)
    assert [r.key for r in reqs] == ["easyjet|MXP|NAP|2027-02-14", "easyjet|LIN|NAP|2027-02-14"]
    t = ReplayTransport()
    t.add("GET", r"GetAllFaresByDate\?departureAirport=MXP&arrivalAirport=NAP", "easyjet/fares_MXP_NAP.json")
    legs = await run(EasyJet(), t, reqs[0])
    assert [(leg.departure.strftime("%H:%M"), str(leg.price_eur)) for leg in legs] == [
        ("05:35", "21.49"), ("12:25", "21.49"), ("16:55", "21.49"), ("21:05", "21.49")]  # fmt: skip
    assert (
        legs[0].service == "U2 3577"
        and not legs[0].converted
        and "isOneWay=on" in (legs[0].booking_url or "")
    )
    back = EasyJet().follow_up(trip, reqs[0], legs)
    assert [r.key for r in back] == ["easyjet|NAP|LIN|2027-02-17", "easyjet|NAP|MXP|2027-02-17"]
    assert EasyJet().follow_up(trip, reqs[0], []) == []


async def test_easyjet_marks_prices_from_non_euro_countries_as_converted() -> None:
    trip = TripQuery("milan", (MXP,), OUT, BACK)
    req = Request("easyjet", "k", "back", {}, {"STN": STN, "MXP": MXP})
    body = [{"flightNumber": "4512", "departureAirport": "STN", "arrivalAirport": "MXP", "outboundPrice": 28.83,
             "departureDateTime": "2027-02-17T07:00:00", "arrivalDateTime": "2027-02-17T10:05:00"}]  # fmt: skip
    t = ReplayTransport()
    t.add("GET", r"GetAllFaresByDate", body=json.dumps(body).encode(), content_type="application/json")
    [leg] = await run(EasyJet(), t, req)
    assert leg.converted and leg.duration_min == 125  # 07:00 London -> 10:05 Milan is 2 h 5 min
    assert trip.origin_city == "milan"


def test_easyjet_cap_counts_routes() -> None:
    trip = TripQuery("milan", (MXP,), OUT, BACK)
    dests = [Destination(f"c{i}", (), 1000, routes=(("MXP", f"A{i:02d}"),)) for i in range(70)]
    assert len(EasyJet().plan(trip, dests)) == 60


# --- Wizz Air --------------------------------------------------------------------------------------


async def test_wizzair_timetable_gives_from_prices_per_departure_time() -> None:
    trip = TripQuery("milan", (BGY, MXP), OUT, BACK)
    [req] = WizzAir().plan(
        trip, [Destination("budapest", (BUD,), 790, routes=(("BGY", "BUD"), ("MXP", "BUD")))]
    )
    assert req.direction == "both" and req.params["body"]["flightList"][0]["departureStation"] == "BGY"
    t = ReplayTransport()
    t.add("GET", r"wizzair\.com/en-gb$", body=b'<link href="https://be.wizzair.com/29.33.0/x.css">')
    t.add("POST", r"be\.wizzair\.com/29\.33\.0/Api/search/timetable", "wizzair/timetable_BGY_BUD.json")
    legs = await run(WizzAir(), t, req)
    assert [(leg.from_code, leg.departure.strftime("%H:%M"), str(leg.price_eur)) for leg in legs] == [
        ("MXP", "06:10", "19.99"), ("MXP", "16:00", "19.99")]  # fmt: skip  # originalPrice, the higher one
    assert all(leg.price_kind == "from" and leg.arrival is None for leg in legs)


async def test_wizzair_version_missing_is_a_format_change() -> None:
    trip = TripQuery("milan", (BGY,), OUT, BACK)
    [req] = WizzAir().plan(trip, [Destination("budapest", (BUD,), 790, routes=(("BGY", "BUD"),))])
    t = ReplayTransport()
    t.add("GET", r"wizzair\.com/en-gb$", body=b"<html>new site</html>")
    with pytest.raises(FormatChanged):
        await run(WizzAir(), t, req)


# --- FlixBus ---------------------------------------------------------------------------------------

FX_MILAN, FX_ROME = "40ddcc6e-8646-11e6-9066-549f350fcb0c", "40de90ff-8646-11e6-9066-549f350fcb0c"


async def test_flixbus_direct_available_rides_with_fee() -> None:
    trip = TripQuery("milan", (stop(FX_MILAN, "Milan", "milan"),), OUT, BACK)
    dest = Destination("rome", (stop(FX_ROME, "Rome", "rome"),), 480, routes=((FX_MILAN, FX_ROME),))
    [req] = FlixBus().plan(trip, [dest])
    t = ReplayTransport()
    t.add("GET", r"search/service/v4/search\?from_city_id=40ddcc6e", "flixbus/search_out_rome.json")
    legs = await run(FlixBus(), t, req)
    # 34 direct available rides, 3 of them leave after midnight (they belong to the next day)
    assert len(legs) == 31 and min(leg.price_eur for leg in legs) == Decimal("6.99")
    first = min(legs, key=lambda leg: leg.departure)
    assert first.fee_eur == Decimal("1.39") and first.type == "bus"
    assert first.from_hub.startswith("Milan") and first.departure.date() == OUT
    assert "rideDate=14.02.2027" in (first.booking_url or "")
    [back] = FlixBus().follow_up(trip, req, legs)
    assert back.key == f"flixbus|{FX_ROME}|{FX_MILAN}|2027-02-17"


def test_flixbus_cap_is_40_destinations() -> None:
    trip = TripQuery("milan", (stop("m", "Milan", "milan"),), OUT, BACK)
    dests = [
        Destination(f"c{i}", (stop(f"d{i}", "x", f"c{i}"),), 500, routes=(("m", f"d{i}"),)) for i in range(50)
    ]
    assert len(FlixBus().plan(trip, dests)) == 40


# --- Trenitalia ------------------------------------------------------------------------------------

TI_MILAN, TI_ROME = "830001650", "830008349"


def trenitalia_request(hours: tuple[int, int] = (8, 11)) -> Request:
    trip = TripQuery("milan", (stop(TI_MILAN, "Milano", "milan"),), OUT, BACK, out_hours=hours)
    dest = Destination("rome", (stop(TI_ROME, "Roma", "rome"),), 480, routes=((TI_MILAN, TI_ROME),))
    [req] = Trenitalia().plan(trip, [dest])
    return req


async def test_trenitalia_pages_from_the_hour_range_start() -> None:
    req = trenitalia_request()
    assert req.key == "trenitalia|830001650|830008349|2027-02-14|8-11"
    t = ReplayTransport()
    t.add("POST", r"/ticket/solutions", "trenitalia/solutions_out_roma.json")
    legs = await run(Trenitalia(), t, req)
    # page 1 has 10 trains 08:09-10:59, the last before 11: page 2 is asked (the same fixture again),
    # then a third page; three pages at most
    assert len(t.requests) == 3
    body = json.loads(t.requests[0].content)
    assert body["departureTime"] == "2027-02-14T08:00:00.000" and body["criteria"]["noChanges"] is True
    assert json.loads(t.requests[1].content)["criteria"]["offset"] == 10
    first = legs[0]
    assert (first.service, first.from_hub, first.to_hub, str(first.price_eur)) == (
        "FR 9519",
        "Milano Centrale",
        "Roma Termini",
        "37.90",
    )
    assert first.booking_url is None and first.duration_min == 221


async def test_trenitalia_stops_paging_past_the_range_end() -> None:
    t = ReplayTransport()
    t.add("POST", r"/ticket/solutions", "trenitalia/solutions_out_roma.json")
    await run(Trenitalia(), t, trenitalia_request((8, 9)))
    assert len(t.requests) == 1  # the page already reaches 10:59


async def test_trenitalia_drops_buses_changes_and_unsaleable() -> None:
    sol = json.loads(
        (
            __import__("pathlib").Path(__file__).parent / "fixtures/trenitalia/solutions_out_roma.json"
        ).read_text()
    )
    s = sol["solutions"]
    s[0]["solution"]["status"] = "NOT_SALEABLE"
    s[1]["solution"]["nodes"][0]["train"]["trainCategory"] = "FRECCIALink"
    s[2]["solution"]["nodes"].append(s[2]["solution"]["nodes"][0])
    s[3]["solution"]["price"] = None
    sol["solutions"] = s[:5]
    t = ReplayTransport()
    t.add("POST", r"/ticket/solutions", body=json.dumps(sol).encode(), content_type="application/json")
    legs = await run(Trenitalia(), t, trenitalia_request())
    assert [leg.departure.strftime("%H:%M") for leg in legs] == ["09:09"]


async def test_trenitalia_no_solutions_is_an_empty_answer() -> None:
    t = ReplayTransport()
    t.add("POST", r"/ticket/solutions", status=400, body=b'{"type":"ERROR","message":"There are no travel solutions"}',
          content_type="application/json")  # fmt: skip
    assert await run(Trenitalia(), t, trenitalia_request()) == []


def test_flixbus_asks_the_city_code_before_an_airport_stop() -> None:
    trip = TripQuery("milan", (stop("m", "Milan", "milan"),), OUT, BACK)
    fco, city = stop("f", "Rome Fiumicino Airport", "rome"), stop("r", "Rome", "rome")
    [req] = FlixBus().plan(trip, [Destination("rome", (fco, city), 480, routes=(("m", "f"), ("m", "r")))])
    assert req.params["to_city_id"] == "r"
