import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from lazy_traveler.app import create_app
from lazy_traveler.cities import Origins
from lazy_traveler.config import Settings


def names(origins: Origins, q: str) -> list[str]:
    return [o.name_en for o in origins.suggest(q)]


def test_suggestions_order_and_aliases(con: sqlite3.Connection) -> None:
    o = Origins.load(con)
    assert [x.id for x in o.all if x.id == "forli"] == []  # not a starting city
    assert names(o, "mil") == ["Milan", "Reggio nell'Emilia"]  # starts with, then contains
    assert names(o, "Mailand") == ["Milan"]  # alias
    assert names(o, "ROMA") == ["Rome"]  # exact local name
    assert names(o, "reggio emilia") == ["Reggio nell'Emilia"]
    assert names(o, "emilia") == ["Reggio nell'Emilia"]  # contains
    assert names(o, "  ") == []
    # same rank: more operators first (Milan has five, Rome three, Bergamo one)
    assert names(o, "r") == ["Rome", "Reggio nell'Emilia", "Bergamo"]


def test_find_resolves_a_submitted_name(con: sqlite3.Connection) -> None:
    o = Origins.load(con)
    assert o.find("Milano").id == "milan"  # type: ignore[union-attr]
    assert o.find("berg").id == "bergamo"  # type: ignore[union-attr]
    assert o.find("Paris") is None


def test_detail_shows_the_local_name() -> None:
    from lazy_traveler.cities import Origin

    assert Origin("milan", "Milan", "Milano", "IT", 5, (), ()).detail == "Milano, Italy"
    assert Origin("bari", "Bari", "Bari", "IT", 5, (), ()).detail == "Italy"


def test_cities_endpoint_returns_options(db_path: Path) -> None:
    with TestClient(create_app(Settings(_env_file=None, db_path=db_path))) as c:  # type: ignore[call-arg]
        r = c.get("/cities", params={"q": "mil"})
        assert r.status_code == 200
        assert 'role="option"' in r.text and 'data-value="Milan"' in r.text and "Milano, Italy" in r.text
        assert c.get("/cities", params={"q": "zzz"}).text.strip() == ""
        assert c.get("/healthz").json()["starting_cities"] == 4


def test_app_starts_without_a_database(tmp_path: Path) -> None:
    with TestClient(create_app(Settings(_env_file=None, db_path=tmp_path / "none.sqlite"))) as c:  # type: ignore[call-arg]
        assert c.get("/cities", params={"q": "mil"}).text.strip() == ""
