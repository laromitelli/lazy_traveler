import asyncio
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

import pytest

from lazy_traveler.cities import Origins
from lazy_traveler.config import Settings
from lazy_traveler.providers.base import (
    Blocked,
    Destination,
    Fetch,
    Leg,
    Limits,
    Request,
    TripQuery,
    Unavailable,
    stop_map,
)
from lazy_traveler.providers.http import OperatorClient
from lazy_traveler.search.cache import PriceCache
from lazy_traveler.search.engine import Budget, Searcher, Snapshot
from lazy_traveler.search.models import SearchInput
from lazy_traveler.search.pairing import CityInfo, fees, pair, ranked
from lazy_traveler.search.validation import Invalid, validate

ROME = ZoneInfo("Europe/Rome")
OUT, BACK = date(2027, 2, 14), date(2027, 2, 17)
TODAY = date(2027, 1, 10)


def leg(direction: str, frm: str, to: str, hhmm: str, price: str, *, day: date | None = None, op: str = "ryanair",
        kind: str = "plane", fee: str = "0", minutes: int | None = 120) -> Leg:  # fmt: skip
    day = day or (OUT if direction == "out" else BACK)
    h, m = map(int, hhmm.split(":"))
    dep = datetime(day.year, day.month, day.day, h, m, tzinfo=ROME)
    arr = dep + timedelta(minutes=minutes) if minutes is not None else None
    return Leg(op, kind, direction, frm, to, frm.title(), to.title(), frm, to, dep, arr, minutes, f"X {frm[:2]}{to[:2]}{hhmm}",
               Decimal(price), "exact", False, Decimal(fee), None, datetime.now(UTC))  # fmt: skip


def search_input(**kw: Any) -> SearchInput:
    return replace(SearchInput("milan", OUT, BACK), **kw)


CITIES = {"paris": CityInfo("Paris", "FR", 640), "lanzarote": CityInfo("Arrecife", "ES", 3000)}


# --- pairing ---------------------------------------------------------------------------------------


def test_cheapest_out_and_back_from_any_operator() -> None:
    legs = [
        leg("out", "milan", "paris", "09:00", "30"),
        leg("out", "milan", "paris", "10:00", "20", op="flixbus", kind="bus", fee="1.39"),
        leg("back", "paris", "milan", "18:00", "25"),
        leg("back", "paris", "milan", "19:00", "40"),
    ]
    [trip] = pair(legs, search_input(), CITIES, 90).values()
    assert (trip.out.price_eur, trip.back.price_eur, trip.total_eur) == (
        Decimal("20"),
        Decimal("25"),
        Decimal("46.39"),
    )
    assert trip.operators == ("flixbus", "ryanair") and trip.types == ("bus", "plane")


def test_flixbus_fee_counts_once_for_one_booking() -> None:
    o = leg("out", "milan", "paris", "09:00", "10", op="flixbus", fee="1.39")
    b = leg("back", "paris", "milan", "09:00", "10", op="flixbus", fee="1.39")
    assert fees(o, b) == Decimal("1.39")
    assert fees(o, leg("back", "paris", "milan", "09:00", "10")) == Decimal("1.39")


def test_hours_and_types_filter_departures() -> None:
    legs = [
        leg("out", "milan", "paris", "07:00", "5"),  # before 8
        leg("out", "milan", "paris", "14:00", "6"),  # 14:00 is outside 8-14
        leg("out", "milan", "paris", "13:59", "30"),
        leg("out", "milan", "paris", "10:00", "1", kind="bus", op="flixbus"),  # bus not selected
        leg("back", "paris", "milan", "18:00", "25"),
        leg("back", "paris", "milan", "18:00", "1", day=BACK + timedelta(days=1)),  # wrong day
    ]
    s = search_input(out_hours=(8, 14), types=frozenset({"plane"}))
    [trip] = pair(legs, s, CITIES, 90).values()
    assert trip.out.departure.strftime("%H:%M") == "13:59" and trip.back.price_eur == Decimal("25")


def test_same_day_return_needs_90_minutes_after_arrival() -> None:
    s = search_input(back_date=OUT)
    legs = [
        leg("out", "milan", "paris", "08:00", "10", minutes=90),  # arrives 09:30
        leg("back", "paris", "milan", "10:30", "5", day=OUT),  # only 60 min
        leg("back", "paris", "milan", "11:00", "15", day=OUT),  # 90 min: ok
    ]
    [trip] = pair(legs, s, CITIES, 90).values()
    assert trip.back.departure.strftime("%H:%M") == "11:00"


def test_same_day_with_unknown_arrival_assumes_three_hours() -> None:
    s = search_input(back_date=OUT)
    out = leg("out", "milan", "paris", "08:00", "10", minutes=None)
    early = leg("back", "paris", "milan", "12:00", "5", day=OUT)
    late = leg("back", "paris", "milan", "12:30", "9", day=OUT)
    [trip] = pair([out, early, late], s, CITIES, 90).values()
    assert trip.back is late


def test_no_return_no_trip_and_ranking() -> None:
    legs = [
        leg("out", "milan", "paris", "09:00", "30"), leg("back", "paris", "milan", "18:00", "30"),
        leg("out", "milan", "lanzarote", "09:00", "10"), leg("back", "lanzarote", "milan", "18:00", "10"),
        leg("out", "milan", "rome", "09:00", "1"),  # rome not in CITIES
    ]  # fmt: skip
    trips = pair(legs, search_input(), CITIES, 90)
    assert [t.city for t in ranked(trips.values(), 10)] == ["lanzarote", "paris"]
    assert [t.city for t in ranked(trips.values(), 1)] == ["lanzarote"]


def test_tie_prefers_shorter_travel() -> None:
    legs = [
        leg("out", "milan", "paris", "09:00", "10", minutes=300), leg("out", "milan", "paris", "10:00", "10", minutes=60),
        leg("back", "paris", "milan", "18:00", "10"),
    ]  # fmt: skip
    [trip] = pair(legs, search_input(), CITIES, 90).values()
    assert trip.out.duration_min == 60


# --- cache -----------------------------------------------------------------------------------------


class Clock:
    t = 0.0

    def __call__(self) -> float:
        return self.t


def test_cache_fresh_stale_old_and_empty() -> None:
    clock = Clock()
    c = PriceCache(900, 3600, 21600, clock=clock)
    one = [leg("out", "milan", "paris", "09:00", "10")]
    c.put("k", one)
    c.put("none", [])
    assert c.get("k").stale is False  # type: ignore[union-attr]
    clock.t = 1000
    assert c.get("k").stale is True  # type: ignore[union-attr]
    clock.t = 3700
    assert c.get("k") is None and c.get("none") is not None
    assert c.purge() == 1 and len(c) == 1
    clock.t = 22000
    assert c.get("none") is None


async def test_cache_sends_identical_requests_once() -> None:
    c = PriceCache()
    calls = 0

    async def send() -> list[Leg]:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return [leg("out", "milan", "paris", "09:00", "10")]

    a, b = await asyncio.gather(c.fetch("k", send), c.fetch("k", send))
    assert calls == 1 and a == b and c.get("k") is not None


async def test_cache_keeps_the_request_when_a_waiter_gives_up() -> None:
    c = PriceCache()

    async def send() -> list[Leg]:
        await asyncio.sleep(0.02)
        return []

    t = asyncio.ensure_future(c.fetch("k", send))
    await asyncio.sleep(0)
    t.cancel()
    await asyncio.sleep(0.05)
    assert c.get("k") is not None  # the answer arrived anyway


def test_budget() -> None:
    b = Budget(5)
    assert b.take(3) and not b.take(3) and b.take(2) and b.used == 5


# --- validation ------------------------------------------------------------------------------------


def test_validation_accepts_a_full_search(con: sqlite3.Connection) -> None:
    o = Origins.load(con)
    s = validate({"from": "Milano", "out": "2027-02-14", "back": "2027-02-17", "out_from": "8", "out_to": "14",
                  "min_km": "300", "types": ["plane", "bus"], "max": "10"}, o, today=TODAY)  # fmt: skip
    assert s == SearchInput("milan", OUT, BACK, (8, 14), (0, 24), 300, frozenset({"plane", "bus"}), 10)
    s = validate(
        {"from": "milan", "out": "2027-02-14", "back": "2027-02-14", "types": "plane,train"}, o, today=TODAY
    )
    assert (
        s.types == frozenset({"plane", "train"}) and s.min_km == 100 and s.max_results == 40
    )  # the defaults


@pytest.mark.parametrize(
    ("params", "field", "text"),
    [
        ({"from": ""}, "from", "Choose a starting city"),
        ({"from": "Paris"}, "from", "from the list"),
        ({"out": "2027-01-09"}, "out", "in the past"),
        ({"out": "2028-02-14"}, "out", "more than a year"),
        ({"back": "2027-02-13"}, "back", "before the departure"),
        ({"back": "tomorrow"}, "back", "not a date"),
        ({"out_from": "14", "out_to": "8"}, "out_from", "start must be before"),
        ({"out_from": "8.5"}, "out_from", "whole hours"),
        ({"back": "2027-02-14", "out_from": "12", "back_to": "10"}, "back_from", "Same-day"),
        ({"min_km": "5000"}, "min_km", "0 to 3000"),
        ({"types": ""}, "types", "at least one"),
        ({"types": "boat"}, "types", "Unknown transport"),
        ({"max": "101"}, "max", "1 to 100"),
    ],
)
def test_validation_errors(con: sqlite3.Connection, params: dict[str, str], field: str, text: str) -> None:
    base = {"from": "milan", "out": "2027-02-14", "back": "2027-02-17"}
    with pytest.raises(Invalid) as e:
        validate({**base, **params}, Origins.load(con), today=TODAY)
    assert text in e.value.errors[field]


# --- engine ----------------------------------------------------------------------------------------


class Fake:
    """A provider without HTTP: one 'both' request per destination, answers from a table."""

    name: ClassVar[str] = "ryanair"
    types: ClassVar[frozenset[str]] = frozenset({"plane"})
    limits: ClassVar[Limits] = Limits()
    price_kind: ClassVar[str] = "exact"
    hours_server_side: ClassVar[bool] = False

    def __init__(self, answers: dict[str, list[Leg] | Exception], delay: float = 0) -> None:
        self.answers, self.delay, self.calls = answers, delay, 0

    def plan(self, trip: TripQuery, destinations: list[Destination]) -> list[Request]:
        stops = stop_map(trip, destinations)
        return [Request(self.name, f"fake|{d.city}|{trip.out_date}", "both", {"city": d.city}, stops, (d.city,))
                for d in destinations]  # fmt: skip

    def follow_up(self, trip: TripQuery, request: Request, legs: list[Leg]) -> list[Request]:
        return []

    async def run(self, fetch: Fetch, request: Request) -> list[Leg]:
        self.calls += 1
        await asyncio.sleep(self.delay)
        a = self.answers.get(request.params["city"], [])
        if isinstance(a, Exception):
            raise a
        return a


def add_routes(db_path: Path) -> None:
    con = sqlite3.connect(db_path)
    with con:
        con.executemany(
            "INSERT INTO route VALUES ('ryanair', 'BGY', ?, 'milan', ?, 'plane', 0, ?, ?)",
            [("ACE", "lanzarote", date.today().isoformat(), date.today().isoformat()),
             ("BVA", "paris", date.today().isoformat(), date.today().isoformat())],
        )  # fmt: skip
    con.close()


def searcher(db_path: Path, fake: Fake, **settings: Any) -> Searcher:
    s = Settings(_env_file=None, db_path=db_path, operators=["ryanair"], **settings)  # type: ignore[call-arg]
    clients = {"ryanair": OperatorClient("ryanair", Limits())}
    return Searcher(s, providers={"ryanair": fake}, clients=clients)


async def collect(srch: Searcher, s: SearchInput) -> list[Snapshot]:
    return [snap async for snap in srch.search(s)]


ANSWERS: dict[str, list[Leg] | Exception] = {
    "paris": [leg("out", "milan", "paris", "09:00", "30"), leg("back", "paris", "milan", "18:00", "30")],
    "lanzarote": [
        leg("out", "milan", "lanzarote", "09:00", "40"),
        leg("back", "lanzarote", "milan", "18:00", "50"),
    ],
}


async def test_engine_streams_ranked_trips_and_finishes(db_path: Path) -> None:
    add_routes(db_path)
    srch = searcher(db_path, Fake(ANSWERS))
    snaps = await collect(srch, search_input())
    final = snaps[-1]
    assert final.final and [t.city for t in final.trips] == ["paris", "lanzarote"]
    assert final.trips[1].city_name == "Arrecife" and final.trips[1].distance_km > 2500
    [st] = final.statuses
    assert (st.state, st.destinations, len(st.checked), st.requests) == ("ok", 2, 2, 2)
    assert any(not s.final for s in snaps)  # at least one update before the end


async def test_engine_distance_filter_and_cache(db_path: Path) -> None:
    add_routes(db_path)
    fake = Fake(ANSWERS)
    srch = searcher(db_path, fake)
    final = (await collect(srch, search_input(min_km=2000)))[-1]
    assert [t.city for t in final.trips] == ["lanzarote"] and fake.calls == 1
    final = (await collect(srch, search_input(min_km=2000)))[-1]
    assert fake.calls == 1 and final.statuses[0].cached == 1  # from the cache


async def test_engine_one_failing_destination_is_partial(db_path: Path) -> None:
    add_routes(db_path)
    srch = searcher(db_path, Fake({**ANSWERS, "paris": Unavailable("503")}))
    final = (await collect(srch, search_input()))[-1]
    st = final.statuses[0]
    assert [t.city for t in final.trips] == ["lanzarote"]
    assert (
        st.state == "partial"
        and st.message("Ryanair") == "Ryanair: 1 of 2 destinations checked (some requests failed)"
    )


async def test_engine_all_failing_is_unavailable(db_path: Path) -> None:
    add_routes(db_path)
    srch = searcher(db_path, Fake({"paris": Unavailable("x"), "lanzarote": Unavailable("x")}))
    st = (await collect(srch, search_input()))[-1].statuses[0]
    assert st.state == "unavailable" and st.message("Ryanair") == "Ryanair is unavailable right now"


async def test_engine_blocked_operator_is_skipped(db_path: Path) -> None:
    add_routes(db_path)
    fake = Fake({"paris": Blocked("429"), "lanzarote": Blocked("429")})
    srch = searcher(db_path, fake)
    st = (await collect(srch, search_input()))[-1].statuses[0]
    assert st.state == "blocked"
    srch.clients["ryanair"].health.blocked_until = srch.clients["ryanair"].clock() + 60
    fake.calls = 0
    st = (await collect(srch, search_input(min_km=1)))[-1].statuses[0]
    assert st.state == "blocked" and fake.calls == 0


async def test_engine_time_limit_keeps_what_it_has(db_path: Path) -> None:
    add_routes(db_path)
    srch = searcher(db_path, Fake(ANSWERS, delay=0.5), search_deadline_s=0.05)
    final = (await collect(srch, search_input()))[-1]
    st = final.statuses[0]
    assert final.final and final.trips == [] and st.state == "time_limit"
    assert st.message("Ryanair") == "Ryanair: 0 of 2 destinations checked (time limit)"


async def test_engine_request_budget(db_path: Path) -> None:
    add_routes(db_path)
    srch = searcher(db_path, Fake(ANSWERS), search_max_requests=1)
    final = (await collect(srch, search_input()))[-1]
    st = final.statuses[0]
    assert len(final.trips) == 1 and st.skipped == 1 and st.state == "budget"


async def test_engine_types_without_operators(db_path: Path) -> None:
    add_routes(db_path)
    final = (await collect(searcher(db_path, Fake(ANSWERS)), search_input(types=frozenset({"bus"}))))[-1]
    assert final.trips == [] and final.statuses == []


# --- optional destination ----------------------------------------------------------------------------


def test_options_lists_combinations_cheapest_first() -> None:
    from lazy_traveler.search.pairing import options

    legs = [
        leg("out", "milan", "paris", "09:00", "30"), leg("out", "milan", "paris", "12:00", "20"),
        leg("back", "paris", "milan", "18:00", "25"), leg("back", "paris", "milan", "20:00", "10"),
        leg("out", "milan", "lanzarote", "09:00", "1"), leg("back", "lanzarote", "milan", "09:00", "1"),
    ]  # fmt: skip
    trips = options(legs, search_input(dest="paris"), "paris", CITIES["paris"], 90, 3)
    assert [t.total_eur for t in trips] == [Decimal("30"), Decimal("40"), Decimal("45")]
    assert {t.city for t in trips} == {"paris"}


def test_validation_destination(db_path: Path, con: sqlite3.Connection) -> None:
    add_routes(db_path)
    o, d = Origins.load(con), Origins.load_destinations(con)
    base = {"from": "milan", "out": "2027-02-14", "back": "2027-02-17"}
    assert validate({**base, "to": "Arrecife"}, o, today=TODAY, destinations=d).dest == "lanzarote"
    assert validate({**base, "to": ""}, o, today=TODAY, destinations=d).dest is None
    with pytest.raises(Invalid) as e:
        validate({**base, "to": "Atlantis"}, o, today=TODAY, destinations=d)
    assert "from the list" in e.value.errors["to"]
    with pytest.raises(Invalid) as e:  # the starting city, found through the starting-city list
        validate({**base, "to": "milan"}, o, today=TODAY, destinations=o)
    assert "is the starting city" in e.value.errors["to"]


async def test_engine_with_destination(db_path: Path) -> None:
    add_routes(db_path)
    answers: dict[str, list[Leg] | Exception] = {
        **ANSWERS,
        "paris": [*ANSWERS["paris"], leg("back", "paris", "milan", "20:00", "40")],  # type: ignore[misc]
    }
    fake = Fake(answers)
    final = (await collect(searcher(db_path, fake), search_input(dest="paris", min_km=2000)))[-1]
    assert fake.calls == 1  # only Paris asked; min_km ignored with a destination
    assert [t.total_eur for t in final.trips] == [Decimal("60"), Decimal("70")]
    none = (await collect(searcher(db_path, Fake(ANSWERS)), search_input(dest="rome")))[-1]
    assert none.trips == [] and none.destinations == 0


# --- one way -------------------------------------------------------------------------------------------


def test_one_way_validation(con: sqlite3.Connection) -> None:
    o = Origins.load(con)
    s = validate({"from": "milan", "out": "2027-02-14", "oneway": "1", "back_to": "3"}, o, today=TODAY)
    assert s.one_way and s.back_date == OUT and s.back_hours == (0, 24)
    with pytest.raises(Invalid) as e:  # without the flag the return is still required
        validate({"from": "milan", "out": "2027-02-14"}, o, today=TODAY)
    assert "back" in e.value.errors


def test_one_way_pairing() -> None:
    from lazy_traveler.search.pairing import options

    legs = [
        leg("out", "milan", "paris", "09:00", "30"), leg("out", "milan", "paris", "12:00", "20", op="flixbus", fee="1.39"),
        leg("out", "milan", "lanzarote", "09:00", "40"),  # no return needed
        leg("back", "paris", "milan", "18:00", "1"),  # ignored
    ]  # fmt: skip
    s = search_input(one_way=True)
    trips = pair(legs, s, CITIES, 90)
    assert trips["paris"].back is None and trips["paris"].total_eur == Decimal("21.39")
    assert trips["lanzarote"].total_eur == Decimal("40") and trips["lanzarote"].legs == (
        trips["lanzarote"].out,
    )
    assert [t.total_eur for t in options(legs, s, "paris", CITIES["paris"], 90, 5)] == [
        Decimal("21.39"),
        Decimal("30"),
    ]


class OutThenBack(Fake):
    """Asks the outbound first and the return as a follow-up, like most real operators."""

    def plan(self, trip: TripQuery, destinations: list[Destination]) -> list[Request]:
        return [replace(r, direction="out") for r in super().plan(trip, destinations)]

    def follow_up(self, trip: TripQuery, request: Request, legs: list[Leg]) -> list[Request]:
        if request.direction != "out":
            return []
        return [replace(request, key=request.key + "|back", direction="back")]


async def test_one_way_sends_no_return_requests(db_path: Path) -> None:
    add_routes(db_path)
    fake = OutThenBack(ANSWERS)
    final = (await collect(searcher(db_path, fake), search_input(one_way=True)))[-1]
    assert fake.calls == 2 and [t.city for t in final.trips] == ["paris", "lanzarote"]
    fake = OutThenBack(ANSWERS)
    await collect(searcher(db_path, fake), search_input(min_km=1))
    assert fake.calls == 4  # round trip: outbound and return per destination


def test_options_merge_one_train_at_two_stations() -> None:
    from lazy_traveler.search.pairing import options

    rogoredo = replace(leg("out", "milan", "paris", "08:05", "15.90", op="trenitalia", kind="train", minutes=130),
                       service="IC 603")  # fmt: skip
    garibaldi = replace(leg("out", "milan", "paris", "07:50", "15.90", op="trenitalia", kind="train", minutes=145),
                        service="IC 603")  # fmt: skip
    other = replace(
        leg("out", "milan", "paris", "09:00", "17.50", op="trenitalia", kind="train"), service="IC 583"
    )
    bus1, bus2 = (
        leg("out", "milan", "paris", "06:00", "5", op="flixbus"),
        leg("out", "milan", "paris", "07:00", "5", op="flixbus"),
    )
    for b in (bus1, bus2):
        object.__setattr__(b, "service", "")
    back = replace(
        leg("back", "paris", "milan", "18:00", "14.90", op="trenitalia", kind="train"), service="EC 120"
    )
    trips = options([rogoredo, garibaldi, other, bus1, bus2, back], search_input(dest="paris"), "paris",
                    CITIES["paris"], 90, 10)  # fmt: skip
    outs = [t.out for t in trips]
    assert rogoredo in outs and garibaldi not in outs  # same train: the shorter ride kept
    assert other in outs and bus1 in outs and bus2 in outs  # different train; buses have no number


def test_destinations_biggest_cities_first() -> None:
    from lazy_traveler.providers.places import by_size

    far_small = Destination("laureana", (), 961.0)
    near_big = Destination("zurich", (), 220.0)
    mid_big = Destination("rome", (), 480.0)
    tie_far = Destination("lisbon", (), 1683.0)
    tie_near = Destination("lyon", (), 330.0)
    size = {"zurich": 120, "rome": 300, "laureana": 2}
    order = [d.city for d in by_size([far_small, near_big, mid_big, tie_far, tie_near], size)]
    assert order == ["rome", "zurich", "laureana", "lisbon", "lyon"]  # equal size (0): farther first


async def test_engine_says_busy_when_all_slots_are_taken(db_path: Path) -> None:
    add_routes(db_path)
    srch = searcher(db_path, Fake(ANSWERS), max_concurrent_searches=1)
    async with srch.running:  # one search already running
        [snap] = await collect(srch, search_input())
    assert snap.final and snap.busy and snap.trips == [] and snap.requests == 0
    final = (await collect(srch, search_input()))[-1]  # the slot is free again
    assert not final.busy and final.trips
