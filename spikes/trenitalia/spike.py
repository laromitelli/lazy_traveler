#!/usr/bin/env python3
"""Spike S4: can we run a Lazy Traveler search on Trenitalia data?

Throwaway code, not part of the app. Standard library only (Python 3.9+).

Trenitalia has no "reachable destinations" endpoint, so the route network is
discovered by probing a candidate list of cities:

  1. lookup: Trenitalia location id for each city ("Tutte le stazioni" ids
     cover every station of a city)
  2. discovery: one search per candidate; it is direct if a solution with a
     single train exists (cached long term in the real app)
  3. prices: outbound and return searches per direct destination, starting at
     the hour range start, paging (10 per page) until past its end
  4. pair, sort by total, keep top N

Example:
  python3 spike.py --out 2027-02-14 --back 2027-02-17 --out-hours 08:00-14:00 \
      --min-km 300 --max 10 --save-fixtures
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
API = "https://www.lefrecce.it/Channels.Website.BFF.WEB/website"
FIXTURES = Path(__file__).parent / "fixtures"
MAX_PAGES = 8  # 80 trains, enough for a full day on Milan-Rome

HOME = ("Milano", 45.4642, 9.1900)
# Candidate destinations: (Trenitalia search name, lat, lon). In the app this
# comes from our own city table.
CANDIDATES = [
    ("Torino", 45.07, 7.69), ("Genova", 44.41, 8.93), ("Venezia", 45.44, 12.33),
    ("Verona", 45.44, 10.99), ("Padova", 45.41, 11.88), ("Trieste", 45.65, 13.78),
    ("Udine", 46.06, 13.24), ("Bolzano", 46.50, 11.35), ("Trento", 46.07, 11.12),
    ("Bologna", 44.49, 11.34), ("Rimini", 44.06, 12.57), ("Ancona", 43.62, 13.52),
    ("Pescara Centrale", 42.46, 14.21), ("Firenze", 43.77, 11.25), ("Pisa", 43.72, 10.40),
    ("La Spezia", 44.10, 9.82), ("Roma", 41.90, 12.50), ("Napoli", 40.85, 14.27),
    ("Salerno", 40.68, 14.77), ("Bari", 41.12, 16.87), ("Lecce", 40.35, 18.17),
    ("Reggio Calabria", 38.11, 15.65), ("Perugia", 43.11, 12.39),
    ("Parigi", 48.86, 2.35), ("Zurigo", 47.38, 8.54), ("Ginevra", 46.20, 6.14),
    ("Basilea", 47.56, 7.59), ("Monaco di Baviera", 48.14, 11.58),
    ("Vienna", 48.21, 16.37),
]

stats = {"requests": 0, "errors": 0, "slowest": 0.0, "status": {}}
save = False


def call(path, body=None, params=None, fixture=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json"})
    t = time.monotonic()
    stats["requests"] += 1
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
    except Exception as e:  # spike: report and carry on
        stats["errors"] += 1
        print(f"  ! {e} for {path}")
        return None
    finally:
        stats["slowest"] = max(stats["slowest"], time.monotonic() - t)
    if save and fixture:
        FIXTURES.mkdir(exist_ok=True)
        (FIXTURES / fixture).write_bytes(raw)
    return json.loads(raw)


def location(name):
    # The first match can be wrong ("Pescara" -> PESCARA AEROPORTO), so prefer
    # an "all stations" id, then an exact name. The app will store ids by hand.
    res = call("/locations/search", params={"name": name, "limit": 10}) or []
    for pick in (lambda r: r["multistation"] and r["name"].lower().startswith(name.lower()),
                 lambda r: r["name"].lower() == name.lower()):
        for r in res:
            if pick(r):
                return r
    return res[0] if res else None


def solutions(frm, to, date, start="00:00", offset=0, fixture=None):
    body = {
        "departureLocationId": frm, "arrivalLocationId": to,
        "departureTime": f"{date}T{start}:00.000", "adults": 1, "children": 0,
        "criteria": {"frecceOnly": False, "regionalOnly": False, "intercityOnly": False,
                     "tourismOnly": False, "noChanges": True, "order": "DEPARTURE_DATE",
                     "offset": offset, "limit": 10},
        "advancedSearchRequest": {"bestFare": False, "bikeFilter": False},
    }
    return [s["solution"] for s in (call("/ticket/solutions", body, fixture=fixture) or {}).get("solutions", [])]


def is_direct(s):
    # noChanges=true still returns train + FrecciaLink bus combinations
    return len(s["nodes"]) == 1


def cheapest(frm, to, date, hours, fixture=None):
    lo, hi = (hours or "00:00-23:59").split("-")
    best, pages = None, 0
    for page in range(MAX_PAGES):
        sols = solutions(frm, to, date, lo, offset=page * 10, fixture=fixture if page == 0 else None)
        pages += 1
        for s in sols:
            t = s["departureTime"]
            if not t.startswith(date) or t[11:16] > hi:
                continue  # results are not strictly ordered: skip, don't stop
            price = (s.get("price") or {}).get("amount")
            stats["status"][s["status"]] = stats["status"].get(s["status"], 0) + 1
            if is_direct(s) and s["status"] == "SALEABLE" and price is not None:
                if best is None or price < best["price"]["amount"]:
                    best = s
        if len(sols) < 10 or all(x["departureTime"][11:16] > hi or not x["departureTime"].startswith(date) for x in sols):
            break
    return best, pages


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def main():
    global save
    p = argparse.ArgumentParser()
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
    hc = HOME[1:]

    with cf.ThreadPoolExecutor(a.workers) as ex:
        # 1. lookup
        home = location(HOME[0])
        cands = [c for c in CANDIDATES if km(hc, c[1:]) >= a.min_km]
        locs = list(ex.map(lambda c: (c, location(c[0])), cands))
        locs = [(c, l) for c, l in locs if l]
        print(f"home: {home['name']} ({home['id']}); {len(cands)} candidates at least "
              f"{a.min_km:.0f} km away, {len(locs)} found")

        # 2. discovery (route network): any direct train that day?
        t = time.monotonic()
        def probe(cl):
            c, l = cl
            return c, l, any(is_direct(s) for s in solutions(home["id"], l["id"], a.out))
        found = list(ex.map(probe, locs))
        direct = [(c, l) for c, l, ok in found if ok]
        print(f"discovery: {len(direct)} direct, not direct: "
              f"{', '.join(c[0] for c, l, ok in found if not ok) or 'none'} "
              f"({time.monotonic() - t:.1f}s)")

        # 3. prices
        before = stats["requests"]
        t = time.monotonic()
        def both(cl):
            c, l = cl
            o, po = cheapest(home["id"], l["id"], a.out, a.out_hours,
                             fixture="solutions_out_roma.json" if c[0] == "Roma" else None)
            b, pb = cheapest(l["id"], home["id"], a.back, a.back_hours) if o else (None, 0)
            return c, l, o, b, po + pb
        res = list(ex.map(both, direct))
        wall = time.monotonic() - t
        price_reqs = stats["requests"] - before

    # 4. pair, sort, top N
    trips = sorted(((o["price"]["amount"] + b["price"]["amount"], c, l, o, b)
                    for c, l, o, b, _ in res if o and b), key=lambda x: x[0])
    print(f"prices: {price_reqs} requests in {wall:.1f}s; round trips: {len(trips)}, "
          f"showing {min(a.max, len(trips))}\n")
    for i, (total, c, l, o, b) in enumerate(trips[: a.max], 1):
        print(f"{i:>2}. {l['name']:<32} {km(hc, c[1:]):>5.0f} km  total €{total:.2f}")
        for tag, s in (("out ", o), ("back", b)):
            tr = s["trains"][0]
            print(f"      {tag} {tr['acronym']:<3} {tr['name']:<6} {s['origin']} → {s['destination']}"
                  f" {s['departureTime'][11:16]}→{s['arrivalTime'][11:16]} €{s['price']['amount']:.2f}")
    print(f"\nrequests: {stats['requests']}, errors: {stats['errors']}, "
          f"slowest request: {stats['slowest']:.1f}s, train status seen: {stats['status']}")


if __name__ == "__main__":
    main()
