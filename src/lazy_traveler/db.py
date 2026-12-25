"""SQLite access. One file holds the reference data (rebuilt by `build-reference`) and the
route network (kept across rebuilds). WAL mode, because the SD card is slow on small writes."""

import sqlite3
from pathlib import Path

REFERENCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS city (
  id TEXT PRIMARY KEY, name_en TEXT NOT NULL, name_local TEXT NOT NULL, aliases TEXT NOT NULL,
  country TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, timezone TEXT NOT NULL,
  is_origin INTEGER NOT NULL, source TEXT NOT NULL,
  added_by TEXT NOT NULL DEFAULT 'reference');
CREATE TABLE IF NOT EXISTS hub (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, name TEXT NOT NULL, lat REAL, lon REAL, iata TEXT);
CREATE TABLE IF NOT EXISTS hub_city (
  hub_id TEXT NOT NULL REFERENCES hub(id), city_id TEXT NOT NULL REFERENCES city(id),
  role TEXT NOT NULL, km REAL, PRIMARY KEY (hub_id, city_id));
CREATE TABLE IF NOT EXISTS operator_location (
  operator TEXT NOT NULL, code TEXT NOT NULL, level TEXT NOT NULL,
  city_id TEXT NOT NULL REFERENCES city(id), hub_id TEXT REFERENCES hub(id),
  operator_name TEXT, verified INTEGER NOT NULL,
  added_by TEXT NOT NULL DEFAULT 'reference',
  PRIMARY KEY (operator, code, city_id));
CREATE TABLE IF NOT EXISTS place (
  geonames_id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL, lat REAL NOT NULL,
  lon REAL NOT NULL, pop INTEGER NOT NULL, timezone TEXT NOT NULL, aliases TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS place_name (
  name TEXT NOT NULL, geonames_id INTEGER NOT NULL, PRIMARY KEY (name, geonames_id)) WITHOUT ROWID;
"""

# Owned by the route refresh (docs/ROUTE_NETWORK.md, N1). Survives `build-reference`.
ROUTE_SCHEMA = """
CREATE TABLE IF NOT EXISTS route (
  operator TEXT NOT NULL, from_code TEXT NOT NULL, to_code TEXT NOT NULL,
  from_city TEXT NOT NULL, to_city TEXT NOT NULL, type TEXT NOT NULL,
  seasonal INTEGER NOT NULL DEFAULT 0, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
  PRIMARY KEY (operator, from_code, to_code));
CREATE INDEX IF NOT EXISTS route_from_city ON route (from_city);
CREATE TABLE IF NOT EXISTS route_refresh (
  id INTEGER PRIMARY KEY AUTOINCREMENT, operator TEXT NOT NULL, started TEXT NOT NULL,
  finished TEXT, status TEXT NOT NULL, requests INTEGER NOT NULL DEFAULT 0,
  routes_found INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS trenitalia_probe (
  city_a TEXT NOT NULL, city_b TEXT NOT NULL, last_probed TEXT, direct INTEGER,
  PRIMARY KEY (city_a, city_b));
"""

ROUTE_TABLES = ("route", "route_refresh", "trenitalia_probe")


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(REFERENCE_SCHEMA + ROUTE_SCHEMA)
    return con
