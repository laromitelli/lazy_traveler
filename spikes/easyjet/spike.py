#!/usr/bin/env python3
"""Spike S3: can we run a Lazy Traveler search on easyJet data?

Throwaway code, not part of the app. Standard library only (Python 3.9+).

Steps:
  1. routes: the public route map page (www.easyjet.com/en/routemap) embeds
     every airport with coordinates and its direct destinations ("dests")
  2. prices: /api/routepricing/v3/searchfares/GetAllFaresByDate returns every
     flight on one route for a date range, with its price. One request per
     route and direction
  3. apply hour ranges per flight, pair by destination, sort, keep top N

Example:
  python3 spike.py --from MXP,LIN --out 2027-02-14 --back 2027-02-17 \
      --out-hours 08:00-14:00 --min-km 300 --max 10 --save-fixtures
"""
import argparse
import concurrent.futures as cf
import json
import math
import time
import urllib.parse
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
FIXTURES = Path(__file__).parent / "fixtures"
FARES = "https://www.easyjet.com/api/routepricing/v3/searchfares/GetAllFaresByDate"

stats = {"requests": 0, "errors": 0, "slowest": 0.0, "codes": {}}
save = False


def get(url, fixture=None, raw=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/html"})
    t = time.monotonic()
    stats["requests"] += 1
    code, out = None, None
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            code, out = r.status, r.read()
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:  # spike: report and carry on
        code = type(e).__name__
    finally:
        stats["slowest"] = max(stats["slowest"], time.monotonic() - t)
    stats["codes"][code] = stats["codes"].get(code, 0) + 1
    if out is None:
        stats["errors"] += 1
        return None
    if save and fixture:
        FIXTURES.mkdir(exist_ok=True)
        (FIXTURES / fixture).write_bytes(out)
    return out if raw else json.loads(out)


def route_map():
    """Airports from the route map page: code -> {name, lat, long, dests}."""
    html = get("https://www.easyjet.com/en/routemap", raw=True).decode("utf-8", "replace")
    start = html.rfind('[{"code"', 0, html.find('"dests"'))
    depth = 0
    for end in range(start, len(html)):
        depth += {"[": 1, "]": -1}.get(html[end], 0)
        if depth == 0:
            break
    airports = json.loads(html[start:end + 1])
    if save:
        FIXTURES.mkdir(exist_ok=True)
        slim = [{k: a[k] for k in ("code", "name", "lat", "long", "dests")} for a in airports]
        (FIXTURES / "routemap_airports.json").write_text(json.dumps(slim, indent=1))
    return {a["code"]: a for a in airports}


def fares(frm, to, date, fixture=None):
    q = {"departureAirport": frm, "arrivalAirport": to, "currency": "EUR",
         "departureDateFrom": date, "departureDateTo": date}
    return get(FARES + "?" + urllib.parse.urlencode(q), fixture=fixture) or []


def cheapest(flights, date, hours):
    lo, hi = (hours or "00:00-23:59").split("-")
    ok = [f for f in flights if f["departureDateTime"].startswith(date)
          and lo <= f["departureDateTime"][11:16] <= hi and f.get("outboundPrice")]
    return min(ok, key=lambda f: f["outboundPrice"]) if ok else None


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def main():
    global save
    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="hubs", default="MXP,LIN")
    p.add_argument("--home", default="45.4642,9.1900")
    p.add_argument("--out", required=True)
    p.add_argument("--back", required=True)
    p.add_argument("--out-hours")
    p.add_argument("--back-hours")
    p.add_argument("--min-km", type=float, default=0)
    p.add_argument("--workers", type=int, default=5)
    p.add_argument("--max", type=int, default=20)
    p.add_argument("--save-fixtures", action="store_true")
    a = p.parse_args()
    save = a.save_fixtures
    hubs = a.hubs.split(",")
    home = tuple(map(float, a.home.split(",")))

    # 1. routes
    airports = route_map()
    pairs = []
    for h in hubs:
        dests = airports[h]["dests"]
        print(f"routes {h}: {len(dests)} direct")
        pairs += [(h, d) for d in dests if d in airports
                  and km(home, (airports[d]["lat"], airports[d]["long"])) >= a.min_km]
    print(f"route pairs at least {a.min_km:.0f} km away: {len(pairs)}")

    # 2. prices: outbound and return per pair
    def both(pair):
        h, d = pair
        first = pair == pairs[0]
        o = cheapest(fares(h, d, a.out, fixture=f"fares_{h}_{d}.json" if first else None), a.out, a.out_hours)
        b = cheapest(fares(d, h, a.back), a.back, a.back_hours) if o else None
        return h, d, o, b

    t = time.monotonic()
    with cf.ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(both, pairs))
    wall = time.monotonic() - t

    # 3. best per destination city (here: per destination airport), sort
    best = {}
    for h, d, o, b in res:
        if o and b:
            total = o["outboundPrice"] + b["outboundPrice"]
            if d not in best or total < best[d][0]:
                best[d] = (total, o, b)
    trips = sorted(((v[0], d, v[1], v[2]) for d, v in best.items()), key=lambda x: x[0])
    print(f"prices: {stats['requests'] - 1} requests in {wall:.1f}s with {a.workers} workers; "
          f"round trips: {len(trips)}, showing {min(a.max, len(trips))}\n")
    for i, (total, d, o, b) in enumerate(trips[: a.max], 1):
        ap = airports[d]
        print(f"{i:>2}. {ap['name']:<28} {km(home, (ap['lat'], ap['long'])):>5.0f} km  total €{total:.2f}")
        for tag, f in (("out ", o), ("back", b)):
            print(f"      {tag} U2{f['flightNumber']:<5} {f['departureAirport']}→{f['arrivalAirport']}"
                  f" {f['departureDateTime'][11:16]}→{f['arrivalDateTime'][11:16]} €{f['outboundPrice']:.2f}")
    print(f"\nrequests: {stats['requests']}, errors: {stats['errors']}, HTTP codes: {stats['codes']}, "
          f"slowest: {stats['slowest']:.1f}s")


if __name__ == "__main__":
    main()
