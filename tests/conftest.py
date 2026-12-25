import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from lazy_traveler.db import connect

# A tiny reference database: three Italian starting cities and a few destinations.
CITIES = [
    # id, name_en, name_local, aliases, country, lat, lon, tz, is_origin
    ("milan", "Milan", "Milano", ["Milano", "Mailand"], "IT", 45.4643, 9.1895, "Europe/Rome", 1),
    ("rome", "Rome", "Roma", ["Roma"], "IT", 41.8919, 12.5113, "Europe/Rome", 1),
    ("bergamo", "Bergamo", "Bergamo", [], "IT", 45.6950, 9.6700, "Europe/Rome", 1),
    ("forli", "Forlì", "Forlì", ["Forli"], "IT", 44.2227, 12.0407, "Europe/Rome", 0),
    ("reggio-nell-emilia", "Reggio nell'Emilia", "Reggio nell'Emilia", ["Reggio Emilia"], "IT", 44.698, 10.631,
     "Europe/Rome", 1),
    ("paris", "Paris", "Paris", [], "FR", 48.8534, 2.3488, "Europe/Paris", 0),
    ("lanzarote", "Arrecife", "Arrecife", [], "ES", 28.963, -13.547, "Atlantic/Canary", 0),
    ("london", "London", "London", [], "GB", 51.5085, -0.1257, "Europe/London", 0),
]  # fmt: skip
HUBS = [
    ("apt:BGY", "airport", "Milan Bergamo", 45.6739, 9.7042, "BGY", "milan"),
    ("apt:MXP", "airport", "Milan Malpensa", 45.6306, 8.7281, "MXP", "milan"),
    ("apt:ACE", "airport", "Lanzarote", 28.9455, -13.6052, "ACE", "lanzarote"),
    ("apt:LTN", "airport", "London Luton", 51.8747, -0.3683, "LTN", "london"),
    ("apt:LGW", "airport", "London Gatwick", 51.1481, -0.1903, "LGW", "london"),
    ("apt:BVA", "airport", "Paris Beauvais", 49.4544, 2.1128, "BVA", "paris"),
]
OPLOC = [
    ("ryanair", "BGY", "milan"), ("ryanair", "ACE", "lanzarote"), ("ryanair", "BVA", "paris"),
    ("wizzair", "BGY", "milan"), ("wizzair", "MXP", "milan"), ("wizzair", "LTN", "london"),
    ("wizzair", "LGW", "london"), ("easyjet", "MXP", "milan"), ("easyjet", "ACE", "lanzarote"),
    ("flixbus", "fx-milan", "milan"), ("flixbus", "fx-rome", "rome"),
    ("trenitalia", "830001650", "milan"), ("trenitalia", "830008349", "rome"),
    ("trenitalia", "830001700", "bergamo"),
]  # fmt: skip
PLACES = [
    # geonames_id, name, country, lat, lon, pop, tz, aliases
    (2950159, "Berlin", "DE", 52.5244, 13.4105, 3426354, "Europe/Berlin", ["Berlino"]),
    (2867714, "Munich", "DE", 48.1374, 11.5755, 1260391, "Europe/Berlin", ["München"]),
]


def seed(con: sqlite3.Connection) -> None:
    with con:
        con.executemany(
            "INSERT INTO city (id, name_en, name_local, aliases, country, lat, lon, timezone, is_origin, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'test')",
            [(c[0], c[1], c[2], json.dumps(c[3]), *c[4:]) for c in CITIES],
        )
        for hid, kind, name, lat, lon, iata, city in HUBS:
            con.execute("INSERT INTO hub VALUES (?, ?, ?, ?, ?, ?)", (hid, kind, name, lat, lon, iata))
            con.execute("INSERT INTO hub_city VALUES (?, ?, 'primary', NULL)", (hid, city))
        con.executemany(
            "INSERT INTO operator_location (operator, code, level, city_id, hub_id, operator_name, verified) "
            "VALUES (?, ?, 'hub', ?, NULL, NULL, 1)",
            OPLOC,
        )
        for gid, name, cc, lat, lon, pop, tz, aliases in PLACES:
            con.execute("INSERT INTO place VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (gid, name, cc, lat, lon, pop, tz, json.dumps(aliases)))  # fmt: skip
            for n in {name.lower(), *(a.lower() for a in aliases)}:
                con.execute("INSERT OR IGNORE INTO place_name VALUES (?, ?)", (n.replace("ü", "u"), gid))


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "test.sqlite"
    con = connect(path)
    seed(con)
    con.close()
    return path


@pytest.fixture
def con(db_path: Path) -> Iterator[sqlite3.Connection]:
    c = connect(db_path)
    yield c
    c.close()
