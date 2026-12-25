"""Build the reference data (docs/REFERENCE_DATA.md, R5) into the app database and write REVIEW.md.

Inputs, under the data directory:
  raw/                          GeoNames, OurAirports, ISTAT (see data/README.md)
  raw/operators/                output of data/scripts/fetch_operators.py
  curated/trenitalia.csv        reviewed Trenitalia ids
  curated/hub_city_overrides.csv  manual hub -> city decisions

The reference tables are replaced; the route tables and the cities the route refresh added are kept.
"""

import csv
import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lazy_traveler.db import connect
from lazy_traveler.geo import km, norm, slug
from lazy_traveler.refdata.geonames import Cities, GeoCity
from lazy_traveler.refdata.origins import Capoluogo, capoluoghi
from lazy_traveler.refdata.paths import DataPaths

AIRPORT_CITY_KM = 75  # R4: max distance from an airport to the city it is sold as
CHECK_CITIES = [
    "milan",
    "rome",
    "venice",
    "naples",
    "turin",
    "bologna",
    "florence",
    "bari",
    "palermo",
    "catania",
    "london",
    "paris",
    "barcelona",
]
IATA_ALIASES = {"MLH": "BSL"}  # operator code -> OurAirports code (EuroAirport Basel-Mulhouse)
LATIN = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿĀ-ž' .\-]+$")
MAX_ALIAS_LEN = 30

Row = dict[str, Any]


def latin_aliases(g: GeoCity) -> list[str]:
    return [a for a in g.alt if LATIN.match(a) and a[0].isupper() and len(a) <= MAX_ALIAS_LEN]


@dataclass
class Registry:
    city: dict[str, Row] = field(default_factory=dict)
    hub: dict[str, Row] = field(default_factory=dict)
    hub_city: dict[tuple[str, str], Row] = field(default_factory=dict)
    oploc: dict[tuple[str, str, str], Row] = field(default_factory=dict)
    by_geonames: dict[int, str] = field(default_factory=dict)
    report: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    def add_city(
        self,
        g: GeoCity,
        is_origin: bool = False,
        name_local: str | None = None,
        extra_aliases: tuple[str, ...] = (),
    ) -> str:
        cid = self.by_geonames.get(g.geonames_id)
        if cid is None:
            cid = slug(g.name)
            if cid in self.city:
                cid = f"{cid}-{g.country.lower()}"
            if cid in self.city:
                cid = f"{cid}-{g.geonames_id}"
            local = name_local or g.name
            aliases, seen = [], {norm(g.name)}
            for a in [g.ascii, local, *extra_aliases, *latin_aliases(g)]:
                if a and norm(a) not in seen:
                    seen.add(norm(a))
                    aliases.append(a)
            self.city[cid] = {
                "id": cid,
                "name_en": g.name,
                "name_local": local,
                "aliases": aliases,
                "country": g.country,
                "lat": g.lat,
                "lon": g.lon,
                "timezone": g.tz,
                "is_origin": 0,
                "source": f"geonames:{g.geonames_id}",
            }
            self.by_geonames[g.geonames_id] = cid
        if is_origin:
            self.city[cid]["is_origin"] = 1
        return cid

    def add_place(self, name: str, country: str, lat: float, lon: float, tz: str, source: str) -> str:
        """A city that is not in GeoNames cities15000 (small islands, resorts): built from the airport."""
        cid = slug(name)
        if cid in self.city:
            cid = f"{cid}-{country.lower()}"
        self.city.setdefault(
            cid,
            {
                "id": cid,
                "name_en": name,
                "name_local": name,
                "aliases": [],
                "country": country,
                "lat": lat,
                "lon": lon,
                "timezone": tz,
                "is_origin": 0,
                "source": source,
            },
        )
        return cid

    def link(self, hub_id: str, cid: str, role: str) -> None:
        h, c = self.hub[hub_id], self.city[cid]
        d = km(h["lat"], h["lon"], c["lat"], c["lon"]) if h["lat"] is not None else None
        self.hub_city[(hub_id, cid)] = {
            "hub_id": hub_id,
            "city_id": cid,
            "role": role,
            "km": round(d, 1) if d is not None else None,
        }


def load_ourairports(path: Path) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["iata_code"]:
                prev = out.get(r["iata_code"])
                # prefer the row with scheduled service
                if prev is None or (r["scheduled_service"] == "yes" and prev["scheduled_service"] != "yes"):
                    out[r["iata_code"]] = r
    return out


def mentions(name: str) -> Iterator[str]:
    """Places named in an operator's airport name, left to right, longest phrase first at each word:
    'Venice Treviso' -> 'venice treviso', 'venice', 'treviso'."""
    words = norm(re.sub(r"\(.*?\)", " ", name)).split()
    for i in range(len(words)):
        for n in range(len(words) - i, 0, -1):
            yield " ".join(words[i : i + n])


@dataclass
class Assignment:
    primary: GeoCity | None
    physical: GeoCity | None
    note: str
    far: set[str]


def assign_airport(
    cities: Cities, ap: dict[str, str], marketing_names: list[str], operator_city: str | None
) -> Assignment:
    """R4. Primary = the first city named in the operator's airport name ('Milan Bergamo' -> Milan),
    if it is within AIRPORT_CITY_KM; operators' names are tried in order (Ryanair, Wizz Air, easyJet).
    Otherwise the city the airport is in."""
    lat, lon, cc = float(ap["latitude_deg"]), float(ap["longitude_deg"]), ap["iso_country"]
    marketed: GeoCity | None = None
    beyond: list[tuple[str, int]] = []
    for name in marketing_names:
        for g in mentions(name):
            cands = [c for c in cities.named(g, near=(lat, lon), max_km=150) if c.pop >= 15000]
            near = [c for c in cands if km(lat, lon, c.lat, c.lon) <= AIRPORT_CITY_KM]
            beyond += [(c.name, round(km(lat, lon, c.lat, c.lon))) for c in cands if c not in near]
            if near:
                marketed = near[0]
                break
        if marketed:
            break
    physical: GeoCity | None = None
    for name in filter(None, [ap["municipality"], operator_city]):
        for part in re.split(r"[/,(]", name):
            found = cities.named(part.strip(), near=(lat, lon), max_km=30, country=cc)
            if found:
                physical = found[0]
                break
        if physical:
            break
    if physical is None:
        physical = cities.nearest(lat, lon, 20, country=cc)  # else the airport becomes its own place
    note = ""
    if beyond and not marketed:
        far_list = ", ".join(f"{n} ({d} km)" for n, d in sorted(set(beyond)))
        note = f"sold as {far_list}: beyond {AIRPORT_CITY_KM} km"
    return Assignment(marketed or physical, physical, note, {n for n, _ in beyond})


def own_place_name(name: str, far_cities: set[str]) -> str:
    """'Frankfurt Hahn' sold as Frankfurt (beyond the limit) -> 'Hahn'; 'Figari-Corsica' -> 'Figari'."""
    name = re.sub(r"\s*\(.*\)$", "", name)
    for city in far_cities:
        name = re.sub(r"\b" + re.escape(city.split()[0]) + r"\b", "", name, flags=re.I)
    return re.split(r"[/,-]", name.strip(" -/,"))[0].strip()


def add_starting_cities(reg: Registry, caps: list[Capoluogo]) -> dict[str, str]:
    cap_city = {}
    for c in caps:
        if c.city is None:
            reg.report["capoluogo_unmatched"].append(f"{c.name_full}: not found in GeoNames")
            continue
        extra = (c.name_full,) if c.name_full != c.name_local else ()
        cap_city[c.istat] = reg.add_city(c.city, name_local=c.name_local, extra_aliases=extra)
    return cap_city


def add_airports(reg: Registry, cities: Cities, paths: DataPaths) -> None:
    ops = json.loads((paths.operators / "airports.json").read_text())
    names: dict[str, list[str]] = defaultdict(list)
    op_city: dict[str, str] = {}
    op_tz: dict[str, str] = {}
    listed: dict[str, set[str]] = defaultdict(set)
    for op in ("ryanair", "wizzair", "easyjet"):
        for a in ops[op]:
            names[a["iata"]].append(a["name"])
            listed[a["iata"]].add(op)
            if op == "ryanair":
                op_city[a["iata"]] = a["city"]
                op_tz[a["iata"]] = a["tz"]
    ourairports = load_ourairports(paths.raw / "airports.csv")
    for iata in sorted(listed):
        ap = ourairports.get(iata) or ourairports.get(IATA_ALIASES.get(iata, ""))
        if ap is None:
            reg.report["airport_unknown"].append(f"{iata} ({', '.join(names[iata])}): not in OurAirports")
            continue
        lat, lon = float(ap["latitude_deg"]), float(ap["longitude_deg"])
        hub_id = f"apt:{iata}"
        reg.hub[hub_id] = {
            "id": hub_id,
            "type": "airport",
            "name": names[iata][0],
            "lat": lat,
            "lon": lon,
            "iata": iata,
        }
        a = assign_airport(cities, ap, names[iata], op_city.get(iata))
        if a.primary is None:
            candidates = (own_place_name(n, a.far) for n in [op_city.get(iata) or "", *names[iata]])
            place = next(p for p in candidates if p)
            tz = op_tz.get(iata)
            if not tz:
                near = cities.nearest(lat, lon, 5000, min_pop=0, country=ap["iso_country"])
                tz = near.tz if near else "UTC"
            pid = reg.add_place(place, ap["iso_country"], lat, lon, tz, f"ourairports:{iata}")
            reg.report["airport_own_place"].append(
                f"{iata} {names[iata][0]} → new city {reg.city[pid]['name_en']} ({tz})"
            )
        else:
            pid = reg.add_city(a.primary)
        reg.link(hub_id, pid, "primary")
        if a.primary and a.physical and a.physical.geonames_id != a.primary.geonames_id:
            reg.link(hub_id, reg.add_city(a.physical), "also")
        d = reg.hub_city[(hub_id, pid)]["km"]
        if d and d > 60:
            reg.report["airport_near_limit"].append(
                f"{iata} {names[iata][0]} → {reg.city[pid]['name_en']} {d} km"
            )
        if a.note:
            reg.report["airport_beyond_limit"].append(
                f"{iata} {names[iata][0]} → {reg.city[pid]['name_en']}; {a.note}"
            )
        for op in sorted(listed[iata]):
            reg.oploc[(op, iata, pid)] = {
                "operator": op,
                "code": iata,
                "level": "hub",
                "city_id": pid,
                "hub_id": hub_id,
                "operator_name": names[iata][0],
                "verified": 1,
            }


def add_flixbus(reg: Registry, caps: list[Capoluogo], cap_city: dict[str, str], paths: DataPaths) -> None:
    fx = json.loads((paths.operators / "flixbus_origins.json").read_text())
    overrides = paths.curated / "flixbus_overrides.csv"
    if overrides.exists():
        with open(overrides, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                fx[r["istat"]] = {"code": r["code"], "name": r["name"]}
                reg.report["overrides_applied"].append(f"FlixBus {r['istat']} → {r['name']}: {r['note']}")
    for c in caps:
        if c.istat not in cap_city:
            continue
        cid, m = cap_city[c.istat], fx.get(c.istat)
        if m:
            reg.oploc[("flixbus", m["code"], cid)] = {
                "operator": "flixbus",
                "code": m["code"],
                "level": "city",
                "city_id": cid,
                "hub_id": None,
                "operator_name": m["name"],
                "verified": 1,
            }
        else:
            reg.report["flixbus_missing"].append(reg.city[cid]["name_local"])


def add_trenitalia(reg: Registry, caps: list[Capoluogo], cap_city: dict[str, str], paths: DataPaths) -> None:
    by_istat: dict[str, list[dict[str, str]]] = defaultdict(list)
    with open(paths.curated / "trenitalia.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            by_istat[r["istat"]].append(r)
    for c in caps:
        if c.istat not in cap_city:
            continue
        cid = cap_city[c.istat]
        rows = [r for r in by_istat.get(c.istat, []) if r["verified"] == "1"]
        for r in rows:
            hub_id = None
            if r["level"] == "hub":
                hub_id = f"stn:{slug(r['name'])}"
                reg.hub.setdefault(
                    hub_id,
                    {
                        "id": hub_id,
                        "type": "station",
                        "name": r["name"],
                        "lat": None,
                        "lon": None,
                        "iata": None,
                    },
                )
                reg.hub_city[(hub_id, cid)] = {
                    "hub_id": hub_id,
                    "city_id": cid,
                    "role": "primary",
                    "km": None,
                }
            reg.oploc[("trenitalia", r["code"], cid)] = {
                "operator": "trenitalia",
                "code": r["code"],
                "level": r["level"],
                "city_id": cid,
                "hub_id": hub_id,
                "operator_name": r["name"],
                "verified": 1,
            }
        if rows:
            reg.city[cid]["is_origin"] = 1
        else:
            all_rows = by_istat.get(c.istat, [])
            only_bus = any(r["note"].startswith("only buses") for r in all_rows)
            why = "only bus connections (replacement or link bus)" if only_bus else "no Trenitalia station"
            reg.report["not_origin"].append(f"{reg.city[cid]['name_local']} ({c.region}): {why}")


def apply_overrides(reg: Registry, cities: Cities, paths: DataPaths) -> None:
    path = paths.curated / "hub_city_overrides.csv"
    if not path.exists():
        return
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            hub_id = r["hub_id"]
            g = cities.by_id.get(int(r["geonames_id"]))
            if hub_id not in reg.hub or g is None:
                reg.report["override_unknown"].append(f"{hub_id} / geonames {r['geonames_id']}")
                continue
            primary = r["role"] == "primary"
            if primary:
                for link in [link for link in reg.hub_city if link[0] == hub_id]:
                    del reg.hub_city[link]
            cid = reg.add_city(g)
            reg.link(hub_id, cid, r["role"])
            if primary:
                for k, v in list(reg.oploc.items()):
                    if v["hub_id"] == hub_id:
                        del reg.oploc[k]
                        v["city_id"] = cid
                        reg.oploc[(v["operator"], v["code"], cid)] = v
            reg.report["overrides_applied"].append(
                f"{hub_id} → {reg.city[cid]['name_en']} ({r['role']}): {r['note']}"
            )


def build(paths: DataPaths, db_path: Path) -> list[str]:
    """Build and write everything; returns the totals lines of the review report."""
    cities = Cities(paths.raw)
    reg = Registry()
    caps = capoluoghi(cities, paths.raw)
    cap_city = add_starting_cities(reg, caps)
    add_airports(reg, cities, paths)
    add_flixbus(reg, caps, cap_city, paths)
    add_trenitalia(reg, caps, cap_city, paths)
    apply_overrides(reg, cities, paths)
    con = connect(db_path)
    try:
        write(con, reg, cities)
        return write_review(con, reg, caps, paths.review)
    finally:
        con.close()


def write(con: sqlite3.Connection, reg: Registry, cities: Cities) -> None:
    """Replace the reference rows in one transaction. Rows the route refresh added (added_by='routes')
    stay, unless the reference now has the same id, which wins."""
    con.execute("PRAGMA foreign_keys=OFF")
    with con:
        con.execute("DELETE FROM operator_location WHERE added_by='reference'")
        con.execute("DELETE FROM hub_city")
        con.execute("DELETE FROM hub")
        con.execute("DELETE FROM city WHERE added_by='reference'")
        con.executemany(
            "INSERT OR REPLACE INTO city (id, name_en, name_local, aliases, country, lat, lon, timezone, "
            "is_origin, source, added_by) VALUES (:id, :name_en, :name_local, :aliases, :country, :lat, :lon, "
            ":timezone, :is_origin, :source, 'reference')",
            [{**c, "aliases": json.dumps(c["aliases"], ensure_ascii=False)} for c in reg.city.values()],
        )
        con.executemany("INSERT INTO hub VALUES (:id, :type, :name, :lat, :lon, :iata)", reg.hub.values())
        con.executemany("INSERT INTO hub_city VALUES (:hub_id, :city_id, :role, :km)", reg.hub_city.values())
        con.executemany(
            "INSERT OR REPLACE INTO operator_location (operator, code, level, city_id, hub_id, operator_name, "
            "verified, added_by) VALUES (:operator, :code, :level, :city_id, :hub_id, :operator_name, "
            ":verified, 'reference')",
            reg.oploc.values(),
        )
        # operator codes the refresh added for a city that no longer exists
        con.execute("DELETE FROM operator_location WHERE city_id NOT IN (SELECT id FROM city)")
        write_places(con, cities)
    con.execute("PRAGMA foreign_keys=ON")


def write_places(con: sqlite3.Connection, cities: Cities) -> None:
    """GeoNames copy for the route refresh, which matches FlixBus destinations to cities on the Pi
    without the raw files."""
    con.execute("DELETE FROM place_name")
    con.execute("DELETE FROM place")
    con.executemany(
        "INSERT INTO place VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                g.geonames_id,
                g.name,
                g.country,
                g.lat,
                g.lon,
                g.pop,
                g.tz,
                json.dumps(latin_aliases(g)[:20], ensure_ascii=False),
            )
            for g in cities.by_id.values()
        ],
    )
    con.executemany(
        "INSERT OR IGNORE INTO place_name VALUES (?, ?)",
        [(n, g.geonames_id) for n, gs in cities.by_name.items() for g in gs],
    )


def write_review(con: sqlite3.Connection, reg: Registry, caps: list[Capoluogo], path: Path) -> list[str]:
    def q(sql: str, *a: object) -> list[sqlite3.Row]:
        return con.execute(sql, a).fetchall()

    origins = q("SELECT count(*) FROM city WHERE is_origin=1 AND added_by='reference'")[0][0]
    by_op = q(
        "SELECT operator, count(*) FROM operator_location WHERE added_by='reference' "
        "GROUP BY operator ORDER BY operator"
    )
    airports = sum(1 for h in reg.hub.values() if h["type"] == "airport")
    totals = [
        f"- Capoluoghi (ISTAT): **{len(caps)}**; starting cities (served by Trenitalia): **{origins}**",
        f"- Cities: {len(reg.city)}; hubs: {len(reg.hub)} ({airports} airports, "
        f"{len(reg.hub) - airports} stations)",
        "- Operator codes: " + ", ".join(f"{o} {n}" for o, n in by_op),
    ]
    lines = [
        "# Reference data — review report",
        "",
        "Generated by `lazy-traveler build-reference`. Check the lists below by hand; fix problems in",
        "`data/curated/` and rebuild.",
        "",
        "## Totals",
        "",
        *totals,
        "",
    ]
    sections = [
        ("capoluogo_unmatched", "Capoluoghi not found in GeoNames"),
        ("not_origin", "Capoluoghi without a working Trenitalia id (not starting cities in v1)"),
        ("flixbus_missing", "Capoluoghi FlixBus does not list"),
        ("airport_near_limit", "Airports linked to a city 60–75 km away (check)"),
        ("airport_beyond_limit", "Airports sold under a city more than 75 km away (kept in their own city)"),
        ("airport_own_place", "Airports with no GeoNames city nearby (city made from the airport)"),
        ("airport_unknown", "Operator airports missing from OurAirports"),
        ("overrides_applied", "Manual overrides applied"),
        ("override_unknown", "Overrides for unknown hubs"),
    ]
    for key, title in sections:
        items = reg.report.get(key, [])
        lines += [f"## {title} ({len(items)})", "", *(f"- {x}" for x in sorted(items)), ""]

    lines += ["## Main cities, by hand", ""]
    for cid in CHECK_CITIES:
        c = q("SELECT name_en, name_local, country, timezone, is_origin FROM city WHERE id=?", cid)
        if not c:
            lines += [f"- **{cid}**: missing!", ""]
            continue
        name, local, cc, tz, orig = c[0]
        lines.append(f"### {name} ({local}, {cc}, {tz}){' — starting city' if orig else ''}")
        for hid, role, d, hname in q(
            "SELECT hc.hub_id, hc.role, hc.km, h.name FROM hub_city hc JOIN hub h ON h.id=hc.hub_id "
            "WHERE hc.city_id=? AND h.type='airport' ORDER BY hc.role DESC, hc.km",
            cid,
        ):
            lines.append(f"- {hid} {hname}: {role}, {d} km")
        for op, code, lvl, oname in q(
            "SELECT operator, code, level, operator_name FROM operator_location "
            "WHERE city_id=? AND operator IN ('trenitalia','flixbus') AND added_by='reference' ORDER BY operator",
            cid,
        ):
            lines.append(f"- {op} `{code}` ({lvl}): {oname}")
        lines.append("")
    path.write_text("\n".join(lines))
    return totals
