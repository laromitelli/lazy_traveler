#!/usr/bin/env python3
"""Spike S1: can we run a full Lazy Traveler search on Ryanair data alone?

Throwaway code, not part of the app. Standard library only (Python 3.9+).

Steps:
  1. routes: direct destinations from each home airport
  2. outbound: cheapest fare per destination on the departure date (1 request per home airport)
  3. return: cheapest fare back to each home airport, grouped by destination
     country (1 request per country and home airport)
  4. pair by destination city, filter by distance, sort by total, keep top N
  5. build a booking deep link per leg

Example:
  python3 spike.py --from BGY,MXP --out 2027-02-14 --back 2027-02-17 \
      --out-hours 08:00-14:00 --min-km 300 --max 20 --save-fixtures
"""
import argparse
import json
import math
import time
import urllib.parse
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
ROUTES_URL = "https://www.ryanair.com/api/views/locate/searchWidget/routes/en/airport/{iata}"
FARES_URL = "https://services-api.ryanair.com/farfnd/v4/oneWayFares"
FIXTURES = Path(__file__).parent / "fixtures"

stats = {"requests": 0, "seconds": 0.0, "errors": 0}
save = False


def get(url, params=None, fixture=None):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    t = time.monotonic()
    stats["requests"] += 1
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read()
    except Exception as e:  # spike: report and carry on
        stats["errors"] += 1
        print(f"  ! {e} for {url}")
        return None
    finally:
        stats["seconds"] += time.monotonic() - t
    if save and fixture:
        FIXTURES.mkdir(exist_ok=True)
        (FIXTURES / fixture).write_bytes(body)
    return json.loads(body)


def fares(date, hours, **filters):
    params = {
        "currency": "EUR", "market": "en-gb", "language": "en", "adultPaxCount": 1,
        "outboundDepartureDateFrom": date, "outboundDepartureDateTo": date,
        **filters,
    }
    if hours:
        params["outboundDepartureTimeFrom"], params["outboundDepartureTimeTo"] = hours.split("-")
    name = "fares_" + "_".join(f"{k}-{v}" for k, v in filters.items()) + f"_{date}.json"
    data = get(FARES_URL, params, fixture=name)
    return [f["outbound"] for f in (data or {}).get("fares", [])]


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def deep_link(leg):
    d = leg["departureDate"][:10]
    o, a = leg["departureAirport"]["iataCode"], leg["arrivalAirport"]["iataCode"]
    q = {"adults": 1, "teens": 0, "children": 0, "infants": 0, "dateOut": d,
         "isConnectedFlight": "false", "isReturn": "false", "discount": 0,
         "originIata": o, "destinationIata": a}
    return "https://www.ryanair.com/gb/en/trip/flights/select?" + urllib.parse.urlencode(q)


def main():
    global save
    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="hubs", default="BGY,MXP", help="home airports, comma separated")
    p.add_argument("--home", default="45.4642,9.1900", help="home city lat,lon (default Milan)")
    p.add_argument("--out", required=True)
    p.add_argument("--back", required=True)
    p.add_argument("--out-hours", default=None, help="e.g. 08:00-14:00")
    p.add_argument("--back-hours", default=None)
    p.add_argument("--min-km", type=float, default=0)
    p.add_argument("--max", type=int, default=20)
    p.add_argument("--save-fixtures", action="store_true")
    a = p.parse_args()
    save = a.save_fixtures
    hubs = a.hubs.split(",")
    home = tuple(map(float, a.home.split(",")))

    # 1. routes
    dest = {}  # iata -> {city, country, coords}
    for h in hubs:
        routes = get(ROUTES_URL.format(iata=h), fixture=f"routes_{h}.json") or []
        print(f"routes {h}: {len(routes)} direct destinations")
        for r in routes:
            ap = r["arrivalAirport"]
            dest[ap["code"]] = {"city": ap["city"]["code"], "city_name": ap["city"]["name"],
                                "country": ap["country"]["code"],
                                "coords": (ap["coordinates"]["latitude"], ap["coordinates"]["longitude"])}
    far = {k: v for k, v in dest.items() if km(home, v["coords"]) >= a.min_km}
    print(f"destinations: {len(dest)} total, {len(far)} at least {a.min_km:.0f} km away")

    # 2. outbound: cheapest per destination city
    out = {}
    for h in hubs:
        for leg in fares(a.out, a.out_hours, departureAirportIataCode=h):
            ap = leg["arrivalAirport"]["iataCode"]
            if ap not in far:
                continue
            c = far[ap]["city"]
            if c not in out or leg["price"]["value"] < out[c]["price"]["value"]:
                out[c] = leg
    print(f"outbound: fares to {len(out)} cities")

    # 3. return: one request per (destination country, home airport)
    countries = sorted({far[l["arrivalAirport"]["iataCode"]]["country"] for l in out.values()})
    back = {}
    for country in countries:
        for h in hubs:
            for leg in fares(a.back, a.back_hours, departureCountryCode=country, arrivalAirportIataCode=h):
                ap = leg["departureAirport"]["iataCode"]
                c = dest.get(ap, {}).get("city")
                if c in out and (c not in back or leg["price"]["value"] < back[c]["price"]["value"]):
                    back[c] = leg
    print(f"return: fares from {len(back)} cities ({len(countries)} countries x {len(hubs)} airports)")

    # 4. pair, sort, top N
    trips = []
    for c, o in out.items():
        if c in back:
            b = back[c]
            trips.append((o["price"]["value"] + b["price"]["value"], c, o, b))
    trips.sort(key=lambda t: t[0])
    print(f"round trips: {len(trips)}, showing {min(a.max, len(trips))}\n")
    for i, (total, c, o, b) in enumerate(trips[: a.max], 1):
        d = far[o["arrivalAirport"]["iataCode"]]
        print(f"{i:>2}. {d['city_name']:<18} {km(home, d['coords']):>5.0f} km  total €{total:.2f}")
        for tag, leg in (("out ", o), ("back", b)):
            print(f"      {tag} {leg['flightNumber']:<7} {leg['departureAirport']['iataCode']}→"
                  f"{leg['arrivalAirport']['iataCode']} {leg['departureDate'][11:16]}→"
                  f"{leg['arrivalDate'][11:16]}  €{leg['price']['value']:.2f}")
        if i == 1:
            print(f"      link {deep_link(o)}")

    print(f"\nrequests: {stats['requests']}, errors: {stats['errors']}, "
          f"time in HTTP: {stats['seconds']:.1f}s")


if __name__ == "__main__":
    main()
