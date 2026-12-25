#!/usr/bin/env python3
"""Fetch operator data needed by the reference build into data/raw/operators/.

  airports   Ryanair active airports, Wizz Air map, easyJet route map
  flixbus    FlixBus city id for each capoluogo (autocomplete, nearest match)
  trenitalia Trenitalia location ids for each capoluogo, each verified with a
             probe search (a 400 or no solution means the id is not usable)

Usage: uv run data/scripts/fetch_operators.py [airports] [flixbus] [trenitalia]   (default: all)
"""
import concurrent.futures as cf
import json
import re
import sys
import urllib.parse

from common import OPS, RAW, http

from lazy_traveler.geo import km, norm
from lazy_traveler.refdata.geonames import Cities
from lazy_traveler.refdata.origins import capoluoghi

WORKERS = 3
PROBE_DATE = "2027-02-10"  # a Wednesday, inside the sales window
ROMA, MILANO = 830008349, 830001650
SARDINIA = {"Sardegna"}
CAGLIARI, SASSARI = 830014769, 830012807
# Trenitalia spells some capoluoghi differently from ISTAT
TI_ALIASES = {"Reggio nell'Emilia": ["Reggio Emilia"], "Reggio di Calabria": ["Reggio Calabria"],
              "Bolzano": ["Bolzano/Bozen"], "Aosta": ["Aosta/Aoste"]}
BUS = re.compile(r"bus|link", re.I)
TI = "https://www.lefrecce.it/Channels.Website.BFF.WEB/website"
NOT_A_STATION = re.compile(r"\b(BUS|AEROPORTO|AIRPORT|FERMATA|PORTO|OSPEDALE|FIERA|STADIO|UNIVERSITA)\b", re.I)


def save(name, obj):
    OPS.mkdir(parents=True, exist_ok=True)
    (OPS / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1))
    print(f"  wrote {name}")


def airports():
    print("airports")
    s, b = http("https://www.ryanair.com/api/views/locate/5/airports/en/active")
    ryanair = json.loads(b)
    print(f"  ryanair: {len(ryanair)} airports ({s})")

    s, home = http("https://wizzair.com/en-gb", headers={"Accept": "text/html"})
    version = re.search(r"be\.wizzair\.com/([0-9.]+)", home.decode("utf-8", "replace")).group(1)
    s, b = http(f"https://be.wizzair.com/{version}/Api/asset/map?languageCode=en-gb",
                headers={"Origin": "https://wizzair.com", "Referer": "https://wizzair.com/"})
    wizz = [c for c in json.loads(b)["cities"] if not c.get("isFakeStation")]
    print(f"  wizzair: {len(wizz)} airports (api {version})")

    s, b = http("https://www.easyjet.com/en/routemap", headers={"Accept": "text/html"})
    html = b.decode("utf-8", "replace")
    start = html.rfind('[{"code"', 0, html.find('"dests"'))
    depth = 0
    for end in range(start, len(html)):
        depth += {"[": 1, "]": -1}.get(html[end], 0)
        if depth == 0:
            break
    easyjet = json.loads(html[start:end + 1])
    print(f"  easyjet: {len(easyjet)} airports")

    save("airports.json", {
        "ryanair": [{"iata": a["code"], "name": a["name"], "city": a["city"]["name"],
                     "country": a["country"]["code"].upper(), "tz": a["timeZone"]} for a in ryanair],
        "wizzair": [{"iata": c["iata"], "name": c["shortName"].strip(), "mac": c.get("mac"),
                     "country": c["countryCode"]} for c in wizz],
        "easyjet": [{"iata": a["code"], "name": re.sub(r"\s*\([A-Z]{3}\)$", "", a["name"])} for a in easyjet],
    })


def flixbus(caps):
    print("flixbus")

    def one(c):
        city = c.city
        for q in dict.fromkeys([c.name_local, city.name]):
            s, b = http("https://global.api.flixbus.com/search/autocomplete/cities?" + urllib.parse.urlencode(
                {"q": q, "lang": "en", "country": "it", "flixbus_cities_only": "false"}))
            best = None
            for r in json.loads(b) if b else []:
                if r.get("country") != "it":
                    continue
                d = km(city.lat, city.lon, r["location"]["lat"], r["location"]["lon"])
                if d <= 25 and (best is None or d < best["km"]):
                    best = {"code": r["id"], "name": r["name"], "km": round(d, 1)}
            if best:
                return c.istat, best
        return c.istat, None

    with cf.ThreadPoolExecutor(WORKERS) as ex:
        res = dict(ex.map(one, caps))
    print(f"  found {sum(1 for v in res.values() if v)} of {len(caps)}")
    save("flixbus_origins.json", res)


def ti_probe(code, to):
    body = {"departureLocationId": code, "arrivalLocationId": to,
            "departureTime": f"{PROBE_DATE}T00:00:00.000", "adults": 1, "children": 0,
            "criteria": {"frecceOnly": False, "regionalOnly": False, "intercityOnly": False,
                         "tourismOnly": False, "noChanges": False, "order": "DEPARTURE_DATE",
                         "offset": 0, "limit": 10},
            "advancedSearchRequest": {"bestFare": False, "bikeFilter": False}}
    s, b = http(f"{TI}/ticket/solutions", body)
    sols = [x["solution"] for x in json.loads(b).get("solutions", [])] if b else []
    # a solution counts only if its first leg is a train, not a FrecciaLink / bus
    by_train = [x for x in sols if x.get("nodes") and not BUS.search(
        (x["nodes"][0].get("train") or {}).get("trainCategory", "") or "")]
    return s, len(sols), len(by_train)


def trenitalia(caps):
    print("trenitalia")

    def one(c):
        names = list(dict.fromkeys([c.name_local, *TI_ALIASES.get(c.name_local, []),
                                    c.city.name, c.city.ascii]))
        seen, cands = set(), []
        for q in names:
            s, b = http(f"{TI}/locations/search?" + urllib.parse.urlencode({"name": q, "limit": 20}))
            for r in json.loads(b) if b else []:
                if r["id"] in seen:
                    continue
                seen.add(r["id"])
                if not any(norm(r["name"]).startswith(norm(n)) for n in names):
                    continue
                if NOT_A_STATION.search(r["name"]):
                    continue
                cands.append(r)
        multi = [r for r in cands if r.get("multistation")]
        picked = multi[:1] if multi else cands[:6]
        out = []
        if c.region in SARDINIA:  # no trains to the mainland: probe inside Sardinia
            target = SASSARI if c.name_local == "Cagliari" else CAGLIARI
        else:
            target = MILANO if c.name_local == "Roma" else ROMA
        for r in picked:
            s, n, by_train = ti_probe(r["id"], target)
            out.append({"code": str(r["id"]), "name": r["name"], "level": "city" if r.get("multistation") else "hub",
                        "probe_status": s, "probe_solutions": n, "probe_by_train": by_train,
                        "verified": s == 200 and by_train > 0})
        return c.istat, {"candidates": [x["name"] for x in cands], "picked": out}

    with cf.ThreadPoolExecutor(WORKERS) as ex:
        res = dict(ex.map(one, caps))
    ok = sum(1 for v in res.values() if any(p["verified"] for p in v["picked"]))
    print(f"  cities with a verified id: {ok} of {len(caps)}")
    save("trenitalia_origins.json", res)


def main():
    steps = sys.argv[1:] or ["airports", "flixbus", "trenitalia"]
    caps = None
    if {"flixbus", "trenitalia"} & set(steps):
        caps = capoluoghi(Cities(RAW), RAW)
    for s in steps:
        {"airports": lambda: airports(), "flixbus": lambda: flixbus(caps),
         "trenitalia": lambda: trenitalia(caps)}[s]()


if __name__ == "__main__":
    main()
