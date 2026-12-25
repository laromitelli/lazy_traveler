#!/usr/bin/env python3
"""Fetch the route network (Phase 4) into data/raw/routes/.

  airlines    Ryanair routes per Italian airport, Wizz Air map, easyJet route map
  flixbus     FlixBus 'reachable' for each starting city (direct only)
  trenitalia  probe searches between starting cities (direct trains only)
              --sample N   only the first N origins (to measure cost)

Needs data/build/reference.sqlite (build.py) for the starting cities and codes.
Usage: python3 fetch_routes.py [airlines] [flixbus] [trenitalia [--sample N]]
"""
import concurrent.futures as cf
import json
import re
import sqlite3
import sys
import time
from datetime import date, timedelta

from common import BUILD, RAW, http, km

OUT = RAW / "routes"
WORKERS = 3
TI = "https://www.lefrecce.it/Channels.Website.BFF.WEB/website"
BUS = re.compile(r"bus|link", re.I)


def db():
    return sqlite3.connect(BUILD / "reference.sqlite")


def save(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=0))
    print(f"  wrote {name}")


def airlines():
    print("airlines")
    t0, n = time.time(), 0
    con = db()
    it = [r[0] for r in con.execute(
        "SELECT ol.code FROM operator_location ol JOIN city c ON c.id = ol.city_id "
        "WHERE ol.operator='ryanair' AND c.country='IT'")]
    ryan = {}

    def one(code):
        s, b = http(f"https://www.ryanair.com/api/views/locate/searchWidget/routes/en/airport/{code}")
        return code, s, json.loads(b) if b else None

    with cf.ThreadPoolExecutor(WORKERS) as ex:
        for code, s, d in ex.map(one, it):
            n += 1
            if d is None:
                print(f"  ryanair {code}: HTTP {s}")
                continue
            ryan[code] = [{"to": r["arrivalAirport"]["code"], "seasonal": r.get("seasonal", False),
                           "to_name": r["arrivalAirport"]["name"], "to_country": r["arrivalAirport"]["country"]["code"].upper(),
                           "lat": r["arrivalAirport"]["coordinates"]["latitude"],
                           "lon": r["arrivalAirport"]["coordinates"]["longitude"],
                           "tz": r["arrivalAirport"]["timeZone"]} for r in d if r.get("operator", "FR") == "FR"]

    s, home = http("https://wizzair.com/en-gb", headers={"Accept": "text/html"})
    version = re.search(r"be\.wizzair\.com/([0-9.]+)", home.decode("utf-8", "replace")).group(1)
    s, b = http(f"https://be.wizzair.com/{version}/Api/asset/map?languageCode=en-gb",
                headers={"Origin": "https://wizzair.com", "Referer": "https://wizzair.com/"})
    wizz = {c["iata"]: [x["iata"] for x in c["connections"] if x.get("isDirectFlight")]
            for c in json.loads(b)["cities"] if not c.get("isFakeStation")}
    n += 2

    s, b = http("https://www.easyjet.com/en/routemap", headers={"Accept": "text/html"})
    html = b.decode("utf-8", "replace")
    start = html.rfind('[{"code"', 0, html.find('"dests"'))
    depth = 0
    for end in range(start, len(html)):
        depth += {"[": 1, "]": -1}.get(html[end], 0)
        if depth == 0:
            break
    easy = {a["code"]: a.get("dests", []) for a in json.loads(html[start:end + 1])}
    n += 1
    print(f"  ryanair {len(ryan)} IT airports, {sum(map(len, ryan.values()))} routes; "
          f"wizzair {sum(map(len, wizz.values()))} routes; easyjet {sum(map(len, easy.values()))} routes; "
          f"{n} requests, {time.time() - t0:.1f} s")
    save("airlines.json", {"fetched": date.today().isoformat(), "ryanair": ryan, "wizzair": wizz, "easyjet": easy})


def flixbus():
    print("flixbus")
    t0 = time.time()
    origins = db().execute("SELECT ol.code, ol.city_id FROM operator_location ol JOIN city c ON c.id=ol.city_id "
                           "WHERE ol.operator='flixbus' AND c.is_origin=1").fetchall()

    def one(row):
        code, city = row
        s, b = http(f"https://global.api.flixbus.com/cms/cities/{code}/reachable?language=en&limit=5000")
        if not b:
            return code, {"status": s, "routes": None}
        res = json.loads(b)["result"]
        return code, {"status": s, "city_id": city, "routes": [
            {"to": r["uuid"], "name": r["name"], "country": r["country"], "lat": r["location"]["lat"],
             "lon": r["location"]["lon"], "categories": r.get("transportation_category", []),
             "min_eur": (r.get("price") or {}).get("EUR", {}).get("min"), "popularity": r.get("route_popularity")}
            for r in res if r.get("interconnection") is False]}

    with cf.ThreadPoolExecutor(WORKERS) as ex:
        res = dict(ex.map(one, origins))
    ok = [v for v in res.values() if v["routes"] is not None]
    print(f"  {len(ok)} of {len(origins)} origins, {sum(len(v['routes']) for v in ok)} direct routes, "
          f"{len(origins)} requests, {time.time() - t0:.1f} s")
    save("flixbus.json", {"fetched": date.today().isoformat(), "origins": res})


def probe_date():
    d = date.today() + timedelta(days=45)
    return d + timedelta(days=(2 - d.weekday()) % 7)  # a Wednesday about 6 weeks ahead


def ti_direct(a, b, day, max_pages=3):
    """(direct train found, requests used, status). Direct = one node, not a bus."""
    used = 0
    for page in range(max_pages):
        body = {"departureLocationId": int(a), "arrivalLocationId": int(b),
                "departureTime": f"{day.isoformat()}T00:00:00.000", "adults": 1, "children": 0,
                "criteria": {"frecceOnly": False, "regionalOnly": False, "intercityOnly": False,
                             "tourismOnly": False, "noChanges": True, "order": "DEPARTURE_DATE",
                             "offset": page * 10, "limit": 10},
                "advancedSearchRequest": {"bestFare": False, "bikeFilter": False}}
        s, r = http(f"{TI}/ticket/solutions", body)
        used += 1
        sols = [x["solution"] for x in json.loads(r).get("solutions", [])] if r else []
        for so in sols:
            nodes = so.get("nodes") or []
            if len(nodes) == 1 and not BUS.search((nodes[0].get("train") or {}).get("trainCategory") or ""):
                return True, used, s
        if len(sols) < 10:
            return False, used, s
    return False, used, s


def trenitalia(sample=None):
    print("trenitalia")
    t0 = time.time()
    rows = db().execute("SELECT ol.city_id, ol.code FROM operator_location ol JOIN city c ON c.id=ol.city_id "
                        "WHERE ol.operator='trenitalia' AND c.is_origin=1 ORDER BY ol.city_id").fetchall()
    codes = {}
    for city, code in rows:
        codes.setdefault(city, []).append(code)
    cities = sorted(codes)
    pairs = [(a, b) for i, a in enumerate(cities) for b in cities[i + 1:]]
    if sample:
        chosen = set(cities[:sample]) if not isinstance(sample, list) else set(sample)
        pairs = [p for p in pairs if p[0] in chosen or p[1] in chosen]
    day = probe_date()

    def one(pair):
        a, b = pair
        used, found = 0, []
        for ca in codes[a]:
            for cb in codes[b]:
                ok, u, s = ti_direct(ca, cb, day)
                used += u
                if ok:
                    found.append([ca, cb])
        return a, b, found, used

    out, total = [], 0
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        for a, b, found, used in ex.map(one, pairs):
            total += used
            if found:
                out.append({"a": a, "b": b, "codes": found})
    dt = time.time() - t0
    print(f"  {len(pairs)} city pairs, {len(out)} with a direct train, {total} requests, {dt:.0f} s "
          f"(probe day {day})")
    save("trenitalia_sample.json" if sample else "trenitalia.json",
         {"fetched": date.today().isoformat(), "probe_day": day.isoformat(), "pairs": len(pairs),
          "requests": total, "seconds": round(dt), "direct": out})


def main():
    args = sys.argv[1:] or ["airlines", "flixbus", "trenitalia"]
    sample = None
    if "--sample" in args:
        i = args.index("--sample")
        v = args[i + 1]
        sample = v.split(",") if "," in v or not v.isdigit() else int(v)
        del args[i:i + 2]
    for a in args:
        {"airlines": airlines, "flixbus": flixbus, "trenitalia": lambda: trenitalia(sample)}[a]()


if __name__ == "__main__":
    main()
