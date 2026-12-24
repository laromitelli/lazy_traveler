# Spike S6 — FlixBus

**Verdict: ✅ keep.** FlixBus's unofficial JSON endpoints give routes, live
prices and working booking links over plain HTTP, with no key or headless
browser. The catch is cost: **one request per destination and direction**, so a
search must be limited to a subset of destinations.

Tested on 2026-12-25 from a Mac on a home connection (not yet from the Pi).
Throwaway code: [spike.py](spike.py). Saved responses: [fixtures/](fixtures/).

```bash
python3 spike.py --city Milan --out 2027-02-14 --back 2027-02-17 --min-km 300 --max-dest 40 --max 10
```

## Endpoints

| Purpose | Endpoint | Notes |
|---|---|---|
| City lookup | `GET https://global.api.flixbus.com/search/autocomplete/cities?q=Milan&lang=en&flixbus_cities_only=false` | City UUID, coordinates, time zone offset. FlixBus searches by **city**, which covers all its stops (Milan: Lampugnano, San Donato, Assago, Centrale shuttle, ...). |
| Routes from a city | `GET https://global.api.flixbus.com/cms/cities/{city_uuid}/reachable?language=en&limit=5000` | Without `limit` only 100 come back. Milan: **1209 reachable cities, 349 with `interconnection: false`** (direct). Each has UUID, country, coordinates, min/avg duration, a min/avg/max EUR price, popularity. |
| Search, one pair and date | `GET https://global.api.flixbus.com/search/service/v4/search?from_city_id=..&to_city_id=..&departure_date=DD.MM.YYYY&products={"adult":1}&currency=EUR&locale=en&search_by=cities&include_after_midnight_rides=1` | All rides that day, direct and with transfers. Direct = one leg. Each ride: departure/arrival with time zone, stops, duration, price, seats, means of transport (bus or FlixTrain). |
| Public timetable | `https://gtfs.gis.flix.tech/gtfs_generic_eu.zip` | Official GTFS feed (35 MB, updated weekly). Stops and timetables, **no prices**. An alternative source for the route network. |

### Prices

Each ride has `price.total` and `price.total_with_platform_fee`. The platform
fee is **€1.39 per booking** (not per ride). Checked in a browser:

- `shop.flixbus.ie` (English, EUR) shows the ride at €6.99 and the €1.39 fee separately.
- `shop.flixbus.it` shows €8.38, fee included.
- `shop.flixbus.com` follows the browser's locale (USD for a US browser: $11.48).

Lazy Traveler should show `total` and mention the booking fee, and link to
`shop.flixbus.ie` so the site is in English and in euros.

## How a search maps to requests

For *D* direct destinations searched: 1 (lookup, cached) + 1 (routes, cached) +
2 × *D* (outbound and return searches).

Milan, 14 → 17 Feb 2027, min 300 km: 239 direct destinations qualify. The spike
searched the **40 most popular**: 82 requests, **25 s with 5 parallel workers**,
slowest request 8.2 s, no errors. 38 round trips found. All 40 had a direct
outbound ride, so `interconnection: false` is a reliable "direct" flag.

All 239 would take about 480 requests and 2–3 minutes. That is too slow for one
search, so the app needs a destination budget.

## Checklist (from ANALYSIS.md)

| # | Question | Answer |
|---|---|---|
| 1 | Routes | ✅ `reachable` endpoint with a direct flag, coordinates and popularity. GTFS as a backup. |
| 2 | Prices | ✅ All rides for a pair and date, with live prices and seats. Hour ranges must be applied by us. No "anywhere" search. |
| 3 | Booking link | ✅ `https://shop.flixbus.ie/search?departureCity={uuid}&arrivalCity={uuid}&rideDate=14.02.2027&adult=1` opens the results for that route and date. Checked in a browser: the 05:15 Milan → Rome ride showed €6.99, the same as the API. |
| 4 | Protection | ✅ Plain HTTP works. About 90 requests, 5 in parallel: no errors, no blocks. |
| 5 | Cost per search | 2 requests per destination. 40 destinations ≈ 25 s with 5 workers. |
| 6 | Stability | ⬜ Run again around 2026-12-31 and compare with the fixtures. |

## Consequences for the design

- **P4, request budget:** FlixBus needs a cap on destinations per search. Use
  the `reachable` data to choose: popularity, and the min price it gives per
  destination (search the cheapest-looking ones first). Searching the return
  only when an outbound ride exists already saves requests.
- **P5, price cache:** cache per (from city, to city, date). Popular routes
  will be shared across searches.
- **D6, streaming results:** with searches taking 25 s or more, showing results
  as they arrive matters.
- **R2, hubs:** FlixBus works at city level with its own city UUIDs. Our hub
  table needs the FlixBus city UUID per city, not per stop.
- **Platform fee:** one €1.39 fee per booking. A round trip booked as two
  one-way tickets pays it twice.
- **FlixTrain:** some rides are trains (`means_of_transport: train`).
  **Decision: they count as train** for the transport type filter, so they
  show up when only 🚆 Train is selected, and not when only 🚌 Bus is.

## Still to do

- Run the spike from the Raspberry Pi (I3).
- Stability re-run in a week (checklist item 6).
- Check FlixBus's terms of use on automated access (L1).
