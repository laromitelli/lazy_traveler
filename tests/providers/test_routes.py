import json
import sqlite3
from datetime import date

import httpx
import pytest

from lazy_traveler.routes import sources
from lazy_traveler.routes.refresh import Options, refresh_network, refresh_trenitalia
from lazy_traveler.routes.store import CityMatcher, Index
from tests.providers.replay import ReplayTransport, fixture_json

TODAY = date(2027, 1, 10)


def opts(t: ReplayTransport, today: date = TODAY) -> Options:
    return Options(transport=t, backoff_s=0, today=today)


def routes(con: sqlite3.Connection, operator: str) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM route WHERE operator = ? ORDER BY from_code, to_code", (operator,)
    ).fetchall()


def last_run(con: sqlite3.Connection) -> sqlite3.Row:
    return con.execute("SELECT * FROM route_refresh ORDER BY id DESC LIMIT 1").fetchone()


# --- Ryanair ---------------------------------------------------------------------------------------


async def test_ryanair_refresh_keeps_routes_with_a_known_city(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("GET", r"/routes/en/airport/BGY$", "ryanair/routes_BGY.json")
    run = await refresh_network(con, "ryanair", opts(t))
    assert run.status == "ok" and run.requests == 1
    rows = routes(con, "ryanair")
    assert [(r["from_code"], r["to_code"], r["to_city"]) for r in rows] == [
        ("BGY", "ACE", "lanzarote"),
        ("BGY", "BVA", "paris"),
    ]
    assert rows[0]["from_city"] == "milan" and rows[0]["type"] == "plane"
    assert rows[0]["first_seen"] == rows[0]["last_seen"] == "2027-01-10"
    assert "no city for 108 codes" in run.note
    assert last_run(con)["status"] == "ok"


async def test_route_seen_again_keeps_first_seen(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("GET", r"/routes/en/airport/BGY$", "ryanair/routes_BGY.json")
    await refresh_network(con, "ryanair", opts(t))
    await refresh_network(con, "ryanair", opts(t, date(2027, 2, 10)))
    r = routes(con, "ryanair")[0]
    assert (r["first_seen"], r["last_seen"]) == ("2027-01-10", "2027-02-10")


async def test_failed_requests_write_nothing(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("GET", r"/routes/en/airport/BGY$", status=503)
    run = await refresh_network(con, "ryanair", opts(t))
    assert run.status == "failed" and "HTTP 503" in run.note
    assert run.requests == 3  # two retries
    assert routes(con, "ryanair") == []
    assert last_run(con)["status"] == "failed"


async def test_format_change_is_a_failure(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("GET", r"/routes/en/airport/BGY$", body=b"<html>blocked</html>")
    run = await refresh_network(con, "ryanair", opts(t))
    assert run.status == "failed" and "format changed" in run.note


async def test_far_fewer_routes_is_partial_and_keeps_the_old_ones(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("GET", r"/routes/en/airport/BGY$", "ryanair/routes_BGY.json")
    await refresh_network(con, "ryanair", opts(t))
    only_one = [x for x in fixture_json("ryanair/routes_BGY.json") if x["arrivalAirport"]["code"] == "ACE"]  # type: ignore[union-attr]
    t2 = ReplayTransport()
    t2.add(
        "GET", r"/routes/en/airport/BGY$", body=json.dumps(only_one).encode(), content_type="application/json"
    )
    run = await refresh_network(con, "ryanair", opts(t2, date(2027, 2, 10)))
    assert run.status == "partial" and "found 1 routes, 2 before" in run.note
    assert {r["last_seen"] for r in routes(con, "ryanair")} == {"2027-01-10"}


async def test_old_routes_are_deleted_after_180_days(con: sqlite3.Connection) -> None:
    with con:
        con.execute(
            "INSERT INTO route VALUES ('ryanair', 'BGY', 'XXX', 'milan', 'paris', 'plane', 0, '2026-01-01', '2026-01-01')"
        )
    t = ReplayTransport()
    t.add("GET", r"/routes/en/airport/BGY$", "ryanair/routes_BGY.json")
    await refresh_network(con, "ryanair", opts(t))
    assert "XXX" not in {r["to_code"] for r in routes(con, "ryanair")}


# --- Wizz Air and easyJet --------------------------------------------------------------------------


def test_wizz_metro_area_code_is_expanded(con: sqlite3.Connection) -> None:
    cities = [
        {"iata": "BGY", "mac": "MIL", "connections": [{"iata": "LON", "isDirectFlight": True},
                                                      {"iata": "LTN", "isDirectFlight": True},
                                                      {"iata": "XYZ", "isDirectFlight": True},
                                                      {"iata": "BVA", "isDirectFlight": False}]},
        {"iata": "LTN", "mac": "LON", "connections": []},
        {"iata": "LGW", "mac": "LON", "connections": []},
        {"iata": "LON", "mac": "LON", "isFakeStation": True, "connections": []},
    ]  # fmt: skip
    unknown = sources.Unknown()
    found = sources.wizz_routes(cities, Index(con), unknown)
    assert sorted((f.from_code, f.to_code, f.to_city) for f in found) == [
        ("BGY", "LGW", "london"),
        ("BGY", "LTN", "london"),
    ]
    assert unknown.codes == {"XYZ"}


def test_wizz_map_fixture_parses(con: sqlite3.Connection) -> None:
    cities = fixture_json("wizzair/map.json")["cities"]  # type: ignore[index]
    found = sources.wizz_routes(cities, Index(con), sources.Unknown())
    assert {(f.from_code, f.to_code) for f in found} >= {("MXP", "LTN"), ("MXP", "LGW")}


async def test_wizz_refresh_reads_the_api_version_from_the_home_page(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("GET", r"wizzair\.com/en-gb$", body=b'<script src="https://be.wizzair.com/29.33.0/x.js"></script>')
    t.add("GET", r"be\.wizzair\.com/29\.33\.0/Api/asset/map", "wizzair/map.json")
    run = await refresh_network(con, "wizzair", opts(t))
    assert run.status == "ok" and run.requests == 2 and run.routes_found > 0


def test_easyjet_route_map_is_found_in_the_page(con: sqlite3.Connection) -> None:
    html = (
        '<html><script>window.x = {"airports":'
        + json.dumps(fixture_json("easyjet/routemap_airports.json"), separators=(",", ":"))
        + "};</script>"
    )
    airports = sources.easyjet_airports(html)
    assert len(airports) == 167
    found = sources.easyjet_routes(airports, Index(con), sources.Unknown())
    assert ("MXP", "ACE") in {(f.from_code, f.to_code) for f in found}


def test_easyjet_page_without_routes_is_a_format_change() -> None:
    with pytest.raises(sources.FormatChanged):
        sources.easyjet_airports("<html>Access denied</html>")


# --- FlixBus ---------------------------------------------------------------------------------------


def test_flixbus_destinations_are_matched_to_cities(con: sqlite3.Connection) -> None:
    result = fixture_json("flixbus/reachable.json")["result"]  # type: ignore[index]
    match = CityMatcher(con, "flixbus")
    found = {f.to_code: f for f in sources.flixbus_routes("fx-milan", "milan", result, match)}
    by_name = {d["name"]: d["uuid"] for d in result if d["interconnection"] is False}
    assert len(found) == 349 - 2  # the Malpensa and Bergamo airport stops are Milan itself
    assert found[by_name["Paris"]].to_city == "paris"  # existing city
    assert found[by_name["Rome"]].to_city == "rome"
    assert found[by_name["Berlin"]].to_city == "berlin"  # from the GeoNames copy
    assert match.new["berlin"].row["timezone"] == "Europe/Berlin"
    assert found[by_name["Berlin"]].type == "bus"  # bus and FlixTrain: stored as bus
    lisbon = found[by_name["Lisbon"]].to_city  # no place: a city of its own
    assert match.new[lisbon].row["source"] == "flixbus:stop"


def test_flixtrain_only_destination_is_a_train(con: sqlite3.Connection) -> None:
    d = {"uuid": "u1", "name": "Berlin", "country": "de", "interconnection": False,
         "location": {"lat": 52.52, "lon": 13.40}, "transportation_category": ["flixtrain"]}  # fmt: skip
    [f] = sources.flixbus_routes("fx-milan", "milan", [d], CityMatcher(con, "flixbus"))
    assert f.type == "train"


async def test_flixbus_refresh_stores_new_cities_and_codes(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("GET", r"/cms/cities/fx-milan/reachable", "flixbus/reachable.json")
    t.add(
        "GET",
        r"/cms/cities/fx-rome/reachable",
        body=b'{"result": [], "count": 0}',
        content_type="application/json",
    )
    run = await refresh_network(con, "flixbus", opts(t))
    assert run.status == "ok" and run.requests == 2
    assert "new cities" in run.note
    berlin = con.execute("SELECT added_by FROM city WHERE id = 'berlin'").fetchone()
    assert berlin["added_by"] == "routes"
    n = con.execute("SELECT count(*) FROM operator_location WHERE operator='flixbus' AND added_by='routes'")
    assert n.fetchone()[0] >= 340
    # a second refresh finds the same cities by code, and adds none
    run2 = await refresh_network(con, "flixbus", opts(t, date(2027, 2, 10)))
    assert run2.status == "ok" and "new cities" not in run2.note


# --- Trenitalia ------------------------------------------------------------------------------------


def test_probe_day_is_a_wednesday_about_six_weeks_ahead() -> None:
    d = sources.probe_day(TODAY)
    assert d.weekday() == 2 and 45 <= (d - TODAY).days < 52


def test_direct_train_rule() -> None:
    sols = fixture_json("trenitalia/solutions_out_roma.json")["solutions"]  # type: ignore[index]
    assert sources.has_direct_train(sols)
    bus = [{"solution": {"nodes": [{"train": {"trainCategory": "FRECCIALink"}}]}}]
    change = [{"solution": {"nodes": [{"train": {"trainCategory": "Regionale"}}, {"train": {}}]}}]
    assert not sources.has_direct_train(bus) and not sources.has_direct_train(change)


async def test_trenitalia_batch_probes_big_pairs_first_and_stores_both_directions(
    con: sqlite3.Connection,
) -> None:
    t = ReplayTransport()
    # Milan-Rome direct (the fixture), everything else none
    t.add("POST", r"/ticket/solutions", "trenitalia/solutions_out_roma.json")
    no_solutions = b'{"solutions": []}'

    class Router(ReplayTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            ids = {body["departureLocationId"], body["arrivalLocationId"]}
            if ids != {830001650, 830008349}:
                self.requests.append(request)
                return httpx.Response(200, content=no_solutions, request=request)
            return await t.handle_async_request(request)

    run = await refresh_trenitalia(con, opts(Router()), pairs=2)
    assert run.status == "ok" and run.note.startswith("2 pairs probed")
    probed = con.execute("SELECT city_a, city_b, direct FROM trenitalia_probe WHERE last_probed IS NOT NULL")
    # no routes in the database yet, so every city has size 0: alphabetical
    assert sorted(tuple(r) for r in probed) == [("bergamo", "milan", 0), ("bergamo", "rome", 0)]
    run = await refresh_trenitalia(con, opts(Router()), pairs=2)
    assert {(r["from_city"], r["to_city"]) for r in routes(con, "trenitalia")} == {
        ("milan", "rome"),
        ("rome", "milan"),
    }
    assert routes(con, "trenitalia")[0]["type"] == "train"


def test_trenitalia_pairs_big_cities_first_and_by_city(con: sqlite3.Connection) -> None:
    from lazy_traveler.routes.refresh import pairs_to_probe, unprobed
    from lazy_traveler.routes.store import Index

    today = TODAY.isoformat()
    with con:  # rome is big, milan medium, bergamo has no routes arriving
        con.executemany(
            "INSERT INTO route VALUES ('ryanair', ?, ?, ?, ?, 'plane', 0, ?, ?)",
            [(f"X{i}", "FCO", "paris", "rome", today, today) for i in range(5)]
            + [(f"Y{i}", "BGY", "paris", "milan", today, today) for i in range(3)],
        )
    idx = Index(con)
    batch = [(r["city_a"], r["city_b"]) for r in pairs_to_probe(con, idx, 10)]
    assert batch[0] == ("milan", "rome")  # both big
    assert batch.index(("milan", "rome")) < batch.index(("bergamo", "rome"))
    only = pairs_to_probe(con, idx, 10, city="bergamo")
    assert only and all("bergamo" in (r["city_a"], r["city_b"]) for r in only)
    assert unprobed(con) == 3


async def test_trenitalia_first_pass_uses_bigger_batches(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("POST", r"/ticket/solutions", body=b'{"solutions": []}')
    run = await refresh_trenitalia(con, opts(t), pairs=1, first_pass=3)
    assert run.status == "ok" and run.note.startswith("3 pairs probed")


async def test_trenitalia_failed_pairs_wait_for_the_next_batch(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("POST", r"/ticket/solutions", status=503)
    run = await refresh_trenitalia(con, opts(t), pairs=3)
    assert run.status == "failed" and "3 of 3 pairs failed" in run.note
    assert (
        con.execute("SELECT count(*) FROM trenitalia_probe WHERE last_probed IS NOT NULL").fetchone()[0] == 0
    )


def test_airport_stop_belongs_to_the_airport_city(con: sqlite3.Connection) -> None:
    match = CityMatcher(con, "flixbus")
    assert match.city_for("s1", "Bergamo Orio al Serio Airport", "IT", 45.6710, 9.7000) == "milan"
    assert match.city_for("s2", "Paris Beauvais Aeroport", "FR", 49.4540, 2.1100) == "paris"
    assert match.new["milan"].row == {}  # no new city, only the new code
    far = match.city_for("s3", "Somewhere Airport", "IT", 44.0, 11.0)
    assert match.new[far].row["source"] == "flixbus:stop"


async def test_trenitalia_400_means_no_train(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    body = b'{"type":"ERROR","silent":true,"message":"There are no travel solutions with the selected search criteria."}'
    t.add("POST", r"/ticket/solutions", status=400, body=body, content_type="application/json")
    run = await refresh_trenitalia(con, opts(t), pairs=3)
    assert run.status == "ok" and run.requests == 3 and run.note.startswith("3 pairs probed")
    assert con.execute("SELECT sum(direct) FROM trenitalia_probe").fetchone()[0] == 0


async def test_trenitalia_400_without_json_is_a_failure(con: sqlite3.Connection) -> None:
    t = ReplayTransport()
    t.add("POST", r"/ticket/solutions", status=400, body=b"<html>Bad request</html>")
    run = await refresh_trenitalia(con, opts(t), pairs=3)
    assert run.status == "failed"
