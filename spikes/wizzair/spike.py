#!/usr/bin/env python3
"""Spike S2: can we run a Lazy Traveler search on Wizz Air data?

Throwaway code, not part of the app. Standard library only (Python 3.9+).

Wizz Air's exact flight search (/Api/search/search) is behind bot protection
(Kasada, HTTP 429), so it is NOT used. The spike only uses the unprotected
endpoints:

  1. version: the API path contains the site build number (be.wizzair.com/29.33.0)
  2. routes: /Api/asset/map, direct connections per airport
  3. prices: /Api/search/timetable, cheapest price per day for one route, both
     directions in one request (max 2 legs per request). A query for BGY also
     returns MXP flights (same metropolitan area, MIL)
  4. pair, sort by total, keep top N

Example:
  python3 spike.py --from BGY,MXP --out 2027-02-14 --back 2027-02-17 --min-km 300 --max 10 --save-fixtures
"""
import argparse
import concurrent.futures as cf
import json
import math
import re
import time
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
FIXTURES = Path(__file__).parent / "fixtures"
HEADERS = {"User-Agent": UA, "Origin": "https://wizzair.com", "Referer": "https://wizzair.com/",
           "Content-Type": "application/json", "Accept": "application/json"}

stats = {"requests": 0, "errors": 0, "slowest": 0.0, "codes": {}}
save = False


def http(url, body=None, fixture=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=HEADERS)
    t = time.monotonic()
    stats["requests"] += 1
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            out = r.read()
            code = r.status
    except urllib.error.HTTPError as e:
        code, out = e.code, None
    except Exception as e:  # spike: report and carry on
        code, out = str(e), None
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


def api_base():
    html = http("https://wizzair.com/en-gb", raw=True).decode("utf-8", "replace")
    return "https://" + re.search(r"be\.wizzair\.com/[0-9.]+", html).group(0) + "/Api"


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def in_hours(times, hours):
    """Flights of the day that depart inside the hour range."""
    if not hours:
        return times
    lo, hi = hours.split("-")
    return [t for t in times if lo <= t[11:16] <= hi]


def main():
    global save
    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="hubs", default="BGY,MXP")
    p.add_argument("--home", default="45.4642,9.1900")
    p.add_argument("--out", required=True)
    p.add_argument("--back", required=True)
    p.add_argument("--out-hours")
    p.add_argument("--back-hours")
    p.add_argument("--min-km", type=float, default=0)
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--max", type=int, default=20)
    p.add_argument("--save-fixtures", action="store_true")
    a = p.parse_args()
    save = a.save_fixtures
    hubs = a.hubs.split(",")
    home = tuple(map(float, a.home.split(",")))

    base = api_base()
    print(f"api: {base}")

    # 2. routes
    m = http(f"{base}/asset/map?languageCode=en-gb", fixture="map.json")
    airports = {c["iata"]: c for c in m["cities"]}
    dest = {}
    for h in hubs:
        conns = [x for x in airports[h]["connections"] if x["isDirectFlight"]]
        print(f"routes {h}: {len(conns)} direct")
        for x in conns:
            dest.setdefault(x["iata"], set()).add(h)
    far = {d: hs for d, hs in dest.items()
           if d in airports and km(home, (airports[d]["latitude"], airports[d]["longitude"])) >= a.min_km}
    print(f"destinations: {len(dest)}, {len(far)} at least {a.min_km:.0f} km away")

    # 3. prices: one timetable request per destination (out + return)
    def timetable(d):
        h = sorted(far[d])[0]  # BGY also returns MXP flights (MIL area)
        body = {"flightList": [
            {"departureStation": h, "arrivalStation": d, "from": a.out, "to": a.out},
            {"departureStation": d, "arrivalStation": h, "from": a.back, "to": a.back}],
            "priceType": "regular", "adultCount": 1, "childCount": 0, "infantCount": 0}
        return d, http(f"{base}/search/timetable", body,
                       fixture=f"timetable_{h}_{d}.json" if d == sorted(far)[0] else None)

    t = time.monotonic()
    with cf.ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(timetable, sorted(far)))
    wall = time.monotonic() - t

    def best(flights, date, hours):
        ok = [f for f in flights or [] if f["departureDate"].startswith(date)
              and f.get("price") and f["price"]["amount"] > 0 and in_hours(f["departureDates"], hours)]
        return min(ok, key=lambda f: f["price"]["amount"]) if ok else None

    trips, partial = [], 0
    for d, data in res:
        if not data:
            continue
        o = best(data.get("outboundFlights"), a.out, a.out_hours)
        b = best(data.get("returnFlights"), a.back, a.back_hours)
        if o and b:
            trips.append((o["price"]["amount"] + b["price"]["amount"], d, o, b))
            if (a.out_hours and in_hours(o["departureDates"], a.out_hours) != o["departureDates"]) or \
               (a.back_hours and in_hours(b["departureDates"], a.back_hours) != b["departureDates"]):
                partial += 1
    trips.sort(key=lambda x: x[0])
    print(f"prices: {len(res)} requests in {wall:.1f}s with {a.workers} workers; "
          f"round trips: {len(trips)}, showing {min(a.max, len(trips))}")
    if partial:
        print(f"  {partial} trips have flights both inside and outside the hour range: "
              f"the day's cheapest price may belong to a flight outside it")
    print()
    for i, (total, d, o, b) in enumerate(trips[: a.max], 1):
        ap = airports[d]
        print(f"{i:>2}. {ap['shortName']:<22} {km(home, (ap['latitude'], ap['longitude'])):>5.0f} km  total €{total:.2f}")
        for tag, f in (("out ", o), ("back", b)):
            times = ", ".join(x[11:16] for x in f["departureDates"])
            print(f"      {tag} {f['departureStation']}→{f['arrivalStation']} {f['price']['amount']:.2f} "
                  f"{f['price']['currencyCode']} (was {f['originalPrice']['amount']:.2f}), flights at {times}")
        if i == 1:
            print(f"      link https://wizzair.com/en-gb/booking/select-flight/"
                  f"{o['departureStation']}/{o['arrivalStation']}/{a.out}/{a.back}/1/0/0/null")
    print(f"\nrequests: {stats['requests']}, errors: {stats['errors']}, HTTP codes: {stats['codes']}, "
          f"slowest: {stats['slowest']:.1f}s")


if __name__ == "__main__":
    main()
