#!/usr/bin/env python3
"""Build the reference data (docs/REFERENCE_DATA.md) into data/build/reference.sqlite
and write data/REVIEW.md.

Inputs:
  data/raw/                       open data (GeoNames, OurAirports, ISTAT) - see README
  data/raw/operators/             output of fetch_operators.py
  data/curated/trenitalia.csv     reviewed Trenitalia ids (created by propose_trenitalia.py)
  data/curated/hub_city_overrides.csv   manual hub -> city decisions
"""
import csv
import json
import re
import sqlite3
from collections import defaultdict

from common import AIRPORT_CITY_KM, BUILD, CURATED, DATA, OPS, RAW, km, norm, slug
from geonames import Cities
from origins import capoluoghi

CHECK_CITIES = ["milan", "rome", "venice", "naples", "turin", "bologna", "florence", "bari",
                "palermo", "catania", "london", "paris", "barcelona"]
IATA_ALIASES = {"MLH": "BSL"}  # operator code -> OurAirports code (EuroAirport Basel-Mulhouse)
LATIN = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿĀ-ž' .\-]+$")

SCHEMA = """
CREATE TABLE city (
  id TEXT PRIMARY KEY, name_en TEXT NOT NULL, name_local TEXT NOT NULL, aliases TEXT NOT NULL,
  country TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, timezone TEXT NOT NULL,
  is_origin INTEGER NOT NULL, source TEXT NOT NULL);
CREATE TABLE hub (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, name TEXT NOT NULL, lat REAL, lon REAL, iata TEXT);
CREATE TABLE hub_city (
  hub_id TEXT NOT NULL REFERENCES hub(id), city_id TEXT NOT NULL REFERENCES city(id),
  role TEXT NOT NULL, km REAL, PRIMARY KEY (hub_id, city_id));
CREATE TABLE operator_location (
  operator TEXT NOT NULL, code TEXT NOT NULL, level TEXT NOT NULL,
  city_id TEXT NOT NULL REFERENCES city(id), hub_id TEXT REFERENCES hub(id),
  operator_name TEXT, verified INTEGER NOT NULL, PRIMARY KEY (operator, code, city_id));
"""


class Registry:
    def __init__(self):
        self.city, self.hub, self.hub_city, self.oploc = {}, {}, {}, {}
        self.by_geonames = {}

    def add_city(self, g, is_origin=False, name_local=None, extra_aliases=()):
        cid = self.by_geonames.get(g["geonames_id"])
        if cid is None:
            cid = slug(g["name"])
            if cid in self.city:
                cid = f"{cid}-{g['country'].lower()}"
            if cid in self.city:
                cid = f"{cid}-{g['geonames_id']}"
            local = name_local or g["name"]
            names = [g["ascii"], local, *extra_aliases] + [a for a in g["alt"] if LATIN.match(a) and a[0].isupper() and len(a) <= 30]
            aliases, seen = [], {norm(g["name"])}
            for a in names:
                if a and norm(a) not in seen:
                    seen.add(norm(a))
                    aliases.append(a)
            self.city[cid] = {"id": cid, "name_en": g["name"], "name_local": local,
                              "aliases": aliases, "country": g["country"], "lat": g["lat"],
                              "lon": g["lon"], "timezone": g["tz"], "is_origin": 0,
                              "source": f"geonames:{g['geonames_id']}"}
            self.by_geonames[g["geonames_id"]] = cid
        if is_origin:
            self.city[cid]["is_origin"] = 1
        return cid

    def add_place(self, name, country, lat, lon, tz, source):
        """A city that is not in GeoNames cities15000 (small islands, resorts): built from the airport."""
        cid = slug(name)
        if cid in self.city:
            cid = f"{cid}-{country.lower()}"
        self.city.setdefault(cid, {"id": cid, "name_en": name, "name_local": name, "aliases": [],
                                   "country": country, "lat": lat, "lon": lon, "timezone": tz,
                                   "is_origin": 0, "source": source})
        return cid

    def link(self, hub_id, cid, role):
        h, c = self.hub[hub_id], self.city[cid]
        d = km(h["lat"], h["lon"], c["lat"], c["lon"]) if h["lat"] is not None else None
        self.hub_city[(hub_id, cid)] = {"hub_id": hub_id, "city_id": cid, "role": role,
                                        "km": round(d, 1) if d is not None else None}


def load_airports_csv():
    out = {}
    with open(RAW / "airports.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["iata_code"]:
                prev = out.get(r["iata_code"])
                # prefer the row with scheduled service
                if prev is None or (r["scheduled_service"] == "yes" and prev["scheduled_service"] != "yes"):
                    out[r["iata_code"]] = r
    return out


def mentions(name):
    """Places named in an operator's airport name, left to right, longest phrase first at each word:
    'Venice Treviso' -> 'venice treviso', 'venice', 'treviso'."""
    words = norm(re.sub(r"\(.*?\)", " ", name)).split()
    for i in range(len(words)):
        for n in range(len(words) - i, 0, -1):
            yield " ".join(words[i:i + n])


def assign_airport(cities, ap, marketing_names, operator_city):
    """R4: (primary city, physical city, note). Cities are GeoNames rows.

    Primary = the first city named in the operator's airport name ('Milan Bergamo' -> Milan),
    if it is within AIRPORT_CITY_KM; operators' names are tried in order (Ryanair, Wizz Air, easyJet).
    Otherwise the city the airport is in."""
    lat, lon, cc = float(ap["latitude_deg"]), float(ap["longitude_deg"]), ap["iso_country"]
    marketed, beyond = None, []
    for name in marketing_names:
        for g in mentions(name):
            cands = [c for c in cities.named(g, near=(lat, lon), max_km=150) if c["pop"] >= 15000]
            near = [c for c in cands if km(lat, lon, c["lat"], c["lon"]) <= AIRPORT_CITY_KM]
            beyond += [(c["name"], round(km(lat, lon, c["lat"], c["lon"]))) for c in cands if c not in near]
            if near:
                marketed = near[0]
                break
        if marketed:
            break
    physical = None
    for name in filter(None, [ap["municipality"], operator_city]):
        for part in re.split(r"[/,(]", name):
            cands = cities.named(part.strip(), near=(lat, lon), max_km=30, country=cc)
            if cands:
                physical = cands[0]
                break
        if physical:
            break
    if physical is None:
        physical = cities.nearest(lat, lon, 20, country=cc)  # else the airport becomes its own place
    primary = marketed or physical
    note = ""
    if beyond and not marketed:
        note = "sold as " + ", ".join(f"{n} ({d} km)" for n, d in sorted(set(beyond))) + f": beyond {AIRPORT_CITY_KM} km"
    return primary, physical, note, {n for n, _ in beyond}


def own_place_name(name, far_cities):
    """'Frankfurt Hahn' sold as Frankfurt (beyond the limit) -> 'Hahn'; 'Figari-Corsica' -> 'Figari'."""
    name = re.sub(r"\s*\(.*\)$", "", name)
    for city in far_cities:
        name = re.sub(r"\b" + re.escape(city.split()[0]) + r"\b", "", name, flags=re.I)
    return re.split(r"[/,-]", name.strip(" -/,"))[0].strip()


def main():
    cities = Cities()
    reg = Registry()
    report = defaultdict(list)

    # 1. starting cities
    caps = capoluoghi(cities)
    cap_city = {}
    for c in caps:
        cid = reg.add_city(c["city"], name_local=c["name_local"],
                           extra_aliases=[c["name_full"]] if c["name_full"] != c["name_local"] else [])
        cap_city[c["istat"]] = cid

    # 2. airports
    ops = json.load(open(OPS / "airports.json"))
    names = defaultdict(list)
    op_city, op_tz = {}, {}
    listed = defaultdict(set)
    for op in ("ryanair", "wizzair", "easyjet"):
        for a in ops[op]:
            names[a["iata"]].append(a["name"])
            listed[a["iata"]].add(op)
            if op == "ryanair":
                op_city[a["iata"]] = a["city"]
                op_tz[a["iata"]] = a["tz"]
    ourairports = load_airports_csv()
    for iata in sorted(listed):
        ap = ourairports.get(iata) or ourairports.get(IATA_ALIASES.get(iata, ""))
        if ap is None:
            report["airport_unknown"].append(f"{iata} ({', '.join(names[iata])}): not in OurAirports")
            continue
        hub_id = f"apt:{iata}"
        reg.hub[hub_id] = {"id": hub_id, "type": "airport", "name": names[iata][0], "lat": float(ap["latitude_deg"]),
                           "lon": float(ap["longitude_deg"]), "iata": iata}
        primary, physical, note, far = assign_airport(cities, ap, names[iata], op_city.get(iata))
        if primary is None:
            lat, lon = float(ap["latitude_deg"]), float(ap["longitude_deg"])
            place = next(p for p in (own_place_name(n, far) for n in [op_city.get(iata) or "", *names[iata]]) if p)
            tz = op_tz.get(iata) or cities.nearest(lat, lon, 5000, min_pop=0, country=ap["iso_country"])["tz"]
            pid = reg.add_place(place, ap["iso_country"], lat, lon, tz, f"ourairports:{iata}")
            report["airport_own_place"].append(f"{iata} {names[iata][0]} → new city {reg.city[pid]['name_en']} ({tz})")
        else:
            pid = reg.add_city(primary)
        reg.link(hub_id, pid, "primary")
        if primary and physical and physical["geonames_id"] != primary["geonames_id"]:
            reg.link(hub_id, reg.add_city(physical), "also")
        d = reg.hub_city[(hub_id, pid)]["km"]
        if d and d > 60:
            report["airport_near_limit"].append(f"{iata} {names[iata][0]} → {reg.city[pid]['name_en']} {d} km")
        if note:
            report["airport_beyond_limit"].append(f"{iata} {names[iata][0]} → {reg.city[pid]['name_en']}; {note}")
        for op in sorted(listed[iata]):
            reg.oploc[(op, iata, pid)] = {"operator": op, "code": iata, "level": "hub", "city_id": pid,
                                         "hub_id": hub_id, "operator_name": names[iata][0], "verified": 1}

    # 3. FlixBus (starting cities)
    fx = json.load(open(OPS / "flixbus_origins.json"))
    for c in caps:
        m = fx.get(c["istat"])
        cid = cap_city[c["istat"]]
        if m:
            reg.oploc[("flixbus", m["code"], cid)] = {"operator": "flixbus", "code": m["code"], "level": "city",
                                                     "city_id": cid, "hub_id": None, "operator_name": m["name"],
                                                     "verified": 1}
        else:
            report["flixbus_missing"].append(reg.city[cid]["name_local"])

    # 4. Trenitalia (curated)
    ti_by_city = defaultdict(list)
    with open(CURATED / "trenitalia.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            ti_by_city[r["istat"]].append(r)
    for c in caps:
        cid = cap_city[c["istat"]]
        rows = [r for r in ti_by_city.get(c["istat"], []) if r["verified"] == "1"]
        for r in rows:
            hub_id = None
            if r["level"] == "hub":
                hub_id = f"stn:{slug(r['name'])}"
                reg.hub.setdefault(hub_id, {"id": hub_id, "type": "station", "name": r["name"],
                                            "lat": None, "lon": None, "iata": None})
                reg.hub_city[(hub_id, cid)] = {"hub_id": hub_id, "city_id": cid, "role": "primary", "km": None}
            reg.oploc[("trenitalia", r["code"], cid)] = {"operator": "trenitalia", "code": r["code"],
                                                        "level": r["level"], "city_id": cid, "hub_id": hub_id,
                                                        "operator_name": r["name"], "verified": 1}
        if rows:
            reg.city[cid]["is_origin"] = 1
        else:
            all_rows = ti_by_city.get(c["istat"], [])
            why = "only bus connections (replacement or link bus)" if any(r["note"].startswith("only buses") for r in all_rows) \
                else "no Trenitalia station"
            report["not_origin"].append(f"{reg.city[cid]['name_local']} ({c['region']}): {why}")

    # 5. manual overrides
    ov = CURATED / "hub_city_overrides.csv"
    if ov.exists():
        with open(ov, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                hub_id = r["hub_id"]
                if hub_id not in reg.hub:
                    report["override_unknown"].append(hub_id)
                    continue
                g = cities.by_id.get(r["geonames_id"])
                for k in [k for k in reg.hub_city if k[0] == hub_id and r["role"] == "primary"]:
                    del reg.hub_city[k]
                cid = reg.add_city(g)
                reg.link(hub_id, cid, r["role"])
                for k, v in list(reg.oploc.items()):
                    if v["hub_id"] == hub_id and r["role"] == "primary":
                        del reg.oploc[k]
                        v["city_id"] = cid
                        reg.oploc[(v["operator"], v["code"], cid)] = v
                report["overrides_applied"].append(f"{hub_id} → {reg.city[cid]['name_en']} ({r['role']}): {r['note']}")

    write(reg, report, caps)


def write(reg, report, caps):
    BUILD.mkdir(exist_ok=True)
    path = BUILD / "reference.sqlite"
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.executemany("INSERT INTO city VALUES (:id,:name_en,:name_local,:aliases,:country,:lat,:lon,:timezone,:is_origin,:source)",
                   [{**c, "aliases": json.dumps(c["aliases"], ensure_ascii=False)} for c in reg.city.values()])
    db.executemany("INSERT INTO hub VALUES (:id,:type,:name,:lat,:lon,:iata)", reg.hub.values())
    db.executemany("INSERT INTO hub_city VALUES (:hub_id,:city_id,:role,:km)", reg.hub_city.values())
    db.executemany("INSERT INTO operator_location VALUES (:operator,:code,:level,:city_id,:hub_id,:operator_name,:verified)",
                   reg.oploc.values())
    db.commit()

    q = lambda sql, *a: db.execute(sql, a).fetchall()
    origins = q("SELECT count(*) FROM city WHERE is_origin=1")[0][0]
    by_op = q("SELECT operator, count(*) FROM operator_location GROUP BY operator ORDER BY operator")
    lines = ["# Reference data — review report", "",
             "Generated by `data/scripts/build.py`. Check the lists below by hand; fix problems in",
             "`data/curated/` and rebuild.", "",
             "## Totals", "",
             f"- Capoluoghi (ISTAT): **{len(caps)}**; starting cities (served by Trenitalia): **{origins}**",
             f"- Cities: {len(reg.city)}; hubs: {len(reg.hub)} "
             f"({sum(1 for h in reg.hub.values() if h['type'] == 'airport')} airports, "
             f"{sum(1 for h in reg.hub.values() if h['type'] == 'station')} stations)",
             "- Operator codes: " + ", ".join(f"{o} {n}" for o, n in by_op), ""]
    sections = [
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
        items = report.get(key, [])
        lines += [f"## {title} ({len(items)})", ""] + [f"- {x}" for x in sorted(items)] + [""]

    lines += ["## Main cities, by hand", ""]
    for cid in CHECK_CITIES:
        c = q("SELECT name_en, name_local, country, timezone, is_origin FROM city WHERE id=?", cid)
        if not c:
            lines += [f"- **{cid}**: missing!", ""]
            continue
        name, local, cc, tz, orig = c[0]
        lines.append(f"### {name} ({local}, {cc}, {tz}){' — starting city' if orig else ''}")
        for hid, role, d, hname in q("SELECT hc.hub_id, hc.role, hc.km, h.name FROM hub_city hc JOIN hub h ON h.id=hc.hub_id "
                                     "WHERE hc.city_id=? AND h.type='airport' ORDER BY hc.role DESC, hc.km", cid):
            lines.append(f"- {hid} {hname}: {role}, {d} km")
        for op, code, lvl, oname in q("SELECT operator, code, level, operator_name FROM operator_location "
                                      "WHERE city_id=? AND operator IN ('trenitalia','flixbus') ORDER BY operator", cid):
            lines.append(f"- {op} `{code}` ({lvl}): {oname}")
        lines.append("")
    (DATA / "REVIEW.md").write_text("\n".join(lines))
    print(f"wrote {path} and {DATA / 'REVIEW.md'}")
    print("\n".join(lines[6:10]))


if __name__ == "__main__":
    main()
