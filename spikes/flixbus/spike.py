#!/usr/bin/env python3
"""Spike S6: can we run a Lazy Traveler search on FlixBus data?

Throwaway code, not part of the app. Standard library only (Python 3.9+).

Steps:
  1. city lookup: FlixBus city id for the home city (autocomplete)
  2. routes: cities reachable from it; keep those flagged as direct
     (interconnection = false) and far enough away
  3. prices: one search per destination and direction (outbound, return),
     in parallel; keep direct rides only (one leg), apply hour ranges
  4. pair, sort by total, keep top N; build a booking link

Example:
  python3 spike.py --city Milan --out 2027-02-14 --back 2027-02-17 \
      --out-hours 08:00-14:00 --min-km 300 --max-dest 40 --max 10 --save-fixtures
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
API = "https://global.api.flixbus.com"
FIXTURES = Path(__file__).parent / "fixtures"

stats = {"requests": 0, "seconds": 0.0, "errors": 0, "slowest": 0.0}
save = False


def get(path, params, fixture=None):
    url = f"{API}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    t = time.monotonic()
    stats["requests"] += 1
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
    except Exception as e:  # spike: report and carry on
        stats["errors"] += 1
        print(f"  ! {e} for {path}")
        return None
    finally:
        dt = time.monotonic() - t
        stats["seconds"] += dt
        stats["slowest"] = max(stats["slowest"], dt)
    if save and fixture:
        FIXTURES.mkdir(exist_ok=True)
        (FIXTURES / fixture).write_bytes(body)
    return json.loads(body)


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def in_hours(iso, hours):
    if not hours:
        return True
    lo, hi = hours.split("-")
    return lo <= iso[11:16] <= hi


def direct_rides(frm, to, date, hours, fixture=None):
    """Cheapest direct ride frm -> to on date, or None."""
    d = date.split("-")
    data = get("/search/service/v4/search", {
        "from_city_id": frm, "to_city_id": to, "departure_date": f"{d[2]}.{d[1]}.{d[0]}",
        "products": json.dumps({"adult": 1}), "currency": "EUR", "locale": "en",
        "search_by": "cities", "include_after_midnight_rides": 1,
    }, fixture=fixture)
    best = None
    for trip in (data or {}).get("trips", []):
        for r in trip["results"].values():
            if (len(r["legs"]) == 1 and r["status"] == "available"
                    and r["departure"]["date"].startswith(date)
                    and in_hours(r["departure"]["date"], hours)):
                if best is None or r["price"]["total"] < best["price"]["total"]:
                    best = r
    return best


def link(frm, to, date):
    d = date.split("-")
    q = {"departureCity": frm, "arrivalCity": to, "rideDate": f"{d[2]}.{d[1]}.{d[0]}", "adult": 1}
    return "https://shop.flixbus.ie/search?" + urllib.parse.urlencode(q)


def main():
    global save
    p = argparse.ArgumentParser()
    p.add_argument("--city", default="Milan")
    p.add_argument("--out", required=True)
    p.add_argument("--back", required=True)
    p.add_argument("--out-hours")
    p.add_argument("--back-hours")
    p.add_argument("--min-km", type=float, default=0)
    p.add_argument("--max-dest", type=int, default=40, help="most popular N destinations only")
    p.add_argument("--workers", type=int, default=5)
    p.add_argument("--max", type=int, default=20)
    p.add_argument("--save-fixtures", action="store_true")
    a = p.parse_args()
    save = a.save_fixtures

    # 1. city lookup
    cities = get("/search/autocomplete/cities",
                 {"q": a.city, "lang": "en", "flixbus_cities_only": "false"},
                 fixture="autocomplete.json") or []
    home = cities[0]
    hc = (home["location"]["lat"], home["location"]["lon"])
    print(f"home: {home['name']} ({home['id']}), {len(home.get('stations') or [])} stations")

    # 2. routes
    reach = get(f"/cms/cities/{home['id']}/reachable", {"language": "en", "limit": 5000},
                fixture="reachable.json") or {"result": []}
    allc = reach["result"]
    direct = [c for c in allc if not c["interconnection"]]
    far = [c for c in direct if km(hc, (c["location"]["lat"], c["location"]["lon"])) >= a.min_km]
    far.sort(key=lambda c: -c.get("route_popularity", 0))
    picked = far[: a.max_dest]
    print(f"reachable: {len(allc)} cities, {len(direct)} flagged direct, "
          f"{len(far)} at least {a.min_km:.0f} km away, searching top {len(picked)}")

    # 3. prices, in parallel
    def both(c):
        o = direct_rides(home["id"], c["uuid"], a.out, a.out_hours,
                         fixture=f"search_out_{c['slug']}.json" if c is picked[0] else None)
        b = direct_rides(c["uuid"], home["id"], a.back, a.back_hours) if o else None
        return c, o, b

    t = time.monotonic()
    with cf.ThreadPoolExecutor(a.workers) as ex:
        results = list(ex.map(both, picked))
    wall = time.monotonic() - t
    no_direct = sum(1 for _, o, _ in results if o is None)

    # 4. pair, sort, top N
    trips = sorted(((o["price"]["total"] + b["price"]["total"], c, o, b)
                    for c, o, b in results if o and b), key=lambda x: x[0])
    print(f"round trips: {len(trips)} (no direct outbound in range for {no_direct}), "
          f"showing {min(a.max, len(trips))}\n")
    for i, (total, c, o, b) in enumerate(trips[: a.max], 1):
        dist = km(hc, (c["location"]["lat"], c["location"]["lon"]))
        print(f"{i:>2}. {c['name']:<18} {dist:>5.0f} km  total €{total:.2f}")
        for tag, r in (("out ", o), ("back", b)):
            print(f"      {tag} {r['departure']['date'][11:16]}→{r['arrival']['date'][11:16]}"
                  f" ({r['duration']['hours']}h{r['duration']['minutes']:02d})"
                  f" {r['legs'][0]['means_of_transport']:<5} €{r['price']['total']:.2f}"
                  f" (+fee €{r['price']['total_with_platform_fee'] - r['price']['total']:.2f})")
        if i == 1:
            print(f"      link {link(home['id'], c['uuid'], a.out)}")

    print(f"\nrequests: {stats['requests']}, errors: {stats['errors']}, "
          f"price searches wall time: {wall:.1f}s with {a.workers} workers, "
          f"slowest request: {stats['slowest']:.1f}s")


if __name__ == "__main__":
    main()
