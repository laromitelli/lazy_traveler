from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from lazy_traveler.app import create_app, sse
from lazy_traveler.config import Settings
from lazy_traveler.search.engine import Searcher, Snapshot
from lazy_traveler.search.models import OperatorStatus, SearchInput, Trip
from lazy_traveler.web.render import chip, leg_time, link, price_label, query_string
from tests.unit.test_search import leg

OUT = (date.today() + timedelta(days=30)).isoformat()
BACK = (date.today() + timedelta(days=33)).isoformat()


def trip() -> Trip:
    o = leg("out", "milan", "paris", "22:30", "24.99", op="flixbus", kind="bus", fee="1.39", minutes=660)
    b = leg("back", "paris", "milan", "06:15", "27.99", op="easyjet")
    return Trip("paris", "Paris", "FR", 640.4, o, b, Decimal("54.37"), Decimal("1.39"))


class FakeSearcher(Searcher):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings, providers={}, clients={})
        self.seen: list[SearchInput] = []

    async def search(self, s: SearchInput) -> AsyncIterator[Snapshot]:
        self.seen.append(s)
        st = OperatorStatus("flixbus", destinations=2, checked={"paris"})
        yield Snapshot([trip()], [st], destinations=2)
        done = OperatorStatus("flixbus", destinations=2, checked={"paris", "rome"})
        bad = OperatorStatus("wizzair", destinations=3, state="unavailable")
        yield Snapshot([trip()], [done, bad], final=True, destinations=4)


def client(db_path: Path) -> tuple[TestClient, FakeSearcher]:
    settings = Settings(_env_file=None, db_path=db_path)  # type: ignore[call-arg]
    fake = FakeSearcher(settings)
    return TestClient(create_app(settings, fake)), fake


def test_search_page_streams(db_path: Path) -> None:
    c, _ = client(db_path)
    with c:
        r = c.get(f"/search?from=Milano&out={OUT}&back={BACK}&min_km=300")
    assert r.status_code == 200
    assert f'data-stream="/search/stream?from=milan&amp;out={OUT}&amp;back={BACK}&amp;min_km=300"' in r.text
    assert 'value="Milan"' in r.text and "<noscript>" in r.text


def test_search_without_javascript_waits(db_path: Path) -> None:
    c, fake = client(db_path)
    with c:
        r = c.get(f"/search?wait=1&from=milan&out={OUT}&back={BACK}&types=bus")
    assert r.status_code == 200 and fake.seen[0].types == frozenset({"bus"})
    html = r.text
    assert "<b>Paris</b><small>France · 640 km</small>" in html
    assert "€54.37" in html and "incl. €1.39 FlixBus fee" in html
    assert "<b>" in html.split("22:30 →")[1][:20]  # arrives the next day
    assert "Wizz Air is unavailable right now" in html and "4 destinations checked." in html
    assert 'target="_blank" rel="noopener noreferrer"' in html


def test_search_errors_show_under_the_fields(db_path: Path) -> None:
    c, fake = client(db_path)
    with c:
        r = c.get(f"/search?from=Atlantis&out={BACK}&back={OUT}&types=plane")
    assert r.status_code == 400 and not fake.seen
    assert "Choose a starting city from the list." in r.text and 'aria-invalid="true"' in r.text
    assert "The return date is before the departure." in r.text
    assert 'value="train" checked' not in r.text and 'value="plane" checked' in r.text


def test_stream_events(db_path: Path) -> None:
    c, _ = client(db_path)
    with c, c.stream("GET", f"/search/stream?from=milan&out={OUT}&back={BACK}") as r:
        body = "".join(r.iter_text())
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [e.split("\n", 1)[0] for e in body.strip().split("\n\n")]
    assert events[0] == "event: results" and events[-1] == "event: done"
    done = body.strip().split("\n\n")[-1]
    assert all(line.startswith(("event:", "data:")) for line in done.splitlines())
    assert "Wizz Air is unavailable right now" in done


def test_status_page(db_path: Path) -> None:
    c, _ = client(db_path)
    with c:
        r = c.get("/status")
    assert r.status_code == 200 and "Price cache: 0 entries" in r.text


def test_sse_framing() -> None:
    assert sse("done", "<a>\n<b>") == "event: done\ndata: <a>\ndata: <b>\n\n"


def test_render_helpers() -> None:
    t = trip()
    assert str(leg_time(t.out)).endswith("→ <b>Mon 15</b> 09:30")  # 14 Feb 2027 is a Sunday
    wizz = replace(t.back, operator="wizzair", price_kind="from", booking_url="https://wizzair.com/x")
    assert price_label(wizz) == "from €27.99" and "Cheapest Wizz Air" in link(wizz)[1]
    train = t.back.__class__(
        **{**t.back.__dict__, "operator": "trenitalia", "booking_url": None, "service": "FR 9550"}
    )
    assert link(train) == (
        "https://www.trenitalia.com/en.html",
        "No direct link: search train FR 9550 on trenitalia.com",
    )
    conv = replace(t.back, converted=True)
    assert price_label(conv) == "≈ €27.99"
    run = OperatorStatus("trenitalia", destinations=25, checked={"a"})
    assert chip(run, False) == ("run", "Trenitalia 1 of 25")
    assert chip(run, True) == ("ok", "Trenitalia")
    s = SearchInput("milan", date(2027, 2, 14), date(2027, 2, 17), (8, 14))
    assert query_string(s, "milan") == "from=milan&out=2027-02-14&back=2027-02-17&out_from=8&out_to=14"
    assert query_string(replace(s, min_km=0), "milan").endswith("&min_km=0")  # 100 is the default


def test_destination_field_and_autocomplete(db_path: Path) -> None:
    from tests.unit.test_search import add_routes

    add_routes(db_path)
    c, fake = client(db_path)
    with c:
        home = c.get("/").text
        assert 'name="min_km" type="number" min="0" max="3000" step="50" value="100"' in home
        assert '<script src="/static/form.js"></script>' in home
        assert (
            'id="everywhere" aria-controls="to-field" checked>' in home
            and 'name="to"' in home
            and 'id="oneway" name="oneway" value="1" aria-controls="back">' in home
        )
        assert "Arrecife" in c.get("/cities?field=to&q=arre").text
        assert "Arrecife" not in c.get("/cities?q=arre").text  # not a starting city
        assert c.get("/cities?field=x&q=a").status_code == 422
        r = c.get(f"/search?wait=1&from=milan&to=Paris&out={OUT}&back={BACK}&min_km=300")
    assert fake.seen[0].dest == "paris" and "From Milan to Paris" in r.text
    assert 'value="Paris"' in r.text and 'id="everywhere" aria-controls="to-field">' in r.text  # unticked
    assert "1 option to Paris." in r.text


def test_one_way_page_and_url(db_path: Path) -> None:
    c, fake = client(db_path)
    with c:
        r = c.get(f"/search?from=milan&out={OUT}&oneway=1")
    assert r.status_code == 200
    assert f'data-stream="/search/stream?from=milan&amp;out={OUT}&amp;oneway=1"' in r.text
    assert 'name="oneway" value="1" aria-controls="back" checked' in r.text
    assert (
        'id="back" name="back" type="date" value="" min=' in r.text
        and " disabled" in r.text.split('id="back"')[1][:120]
    )


def test_one_way_card_has_one_leg() -> None:
    from jinja2 import Environment, FileSystemLoader

    from lazy_traveler.app import WEB
    from lazy_traveler.web.render import HELPERS

    env = Environment(loader=FileSystemLoader(WEB / "templates"), autoescape=True)
    env.globals.update(HELPERS)
    t = trip()
    html = env.get_template("_results.html").render(
        snap=Snapshot([replace(t, back=None, total_eur=Decimal("26.38"))], [], final=True, destinations=1)
    )
    assert html.count('class="leg"') == 1 and "€26.38" in html and ">Back<" not in html


def test_show_more_hides_cards_past_the_page(db_path: Path) -> None:
    c, fake = client(db_path)
    trips = [
        replace(trip(), city=f"c{i}", city_name=f"City {i}", total_eur=Decimal(10 + i)) for i in range(3)
    ]

    async def search(s: SearchInput) -> AsyncIterator[Snapshot]:
        yield Snapshot(trips, [], final=True, destinations=3)

    fake.search = search  # type: ignore[method-assign]
    with c:
        html = c.get(f"/search?wait=1&from=milan&out={OUT}&back={BACK}&max=2").text
    assert html.count('<article class="trip">') == 2 and html.count('<article class="trip" hidden>') == 1
    assert 'class="show-more"' in html and 'data-step="2"' in html and "Show 1 more" in html
    assert f"/search?from=milan&amp;out={OUT}&amp;back={BACK}&amp;max=42" in html  # no-JS: one more page
    assert '<script src="/static/more.js"></script>' in html


def test_busy_search_says_try_again(db_path: Path) -> None:
    c, fake = client(db_path)

    async def search(s: SearchInput) -> AsyncIterator[Snapshot]:
        yield Snapshot([], [], final=True, busy=True)

    fake.search = search  # type: ignore[method-assign]
    with c:
        html = c.get(f"/search?wait=1&from=milan&out={OUT}&back={BACK}").text
    assert "Busy, try again in a minute." in html and "No trips found" not in html
