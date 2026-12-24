# Spike S2 — Wizz Air

**Verdict: 🟨 keep, with reduced precision.** Wizz Air's route map and timetable
endpoints work over plain HTTP and are fast. But the exact flight search is
behind bot protection, so Lazy Traveler only gets the **cheapest price per day
per route**, not the price of each flight.

Tested on 2026-12-25 from a Mac on a home connection (not yet from the Pi).
Throwaway code: [spike.py](spike.py). Saved responses: [fixtures/](fixtures/).

```bash
python3 spike.py --from BGY,MXP --out 2027-02-14 --back 2027-02-17 --out-hours 08:00-14:00 --min-km 300 --max 10
```

## Endpoints

The API path contains the website's build number, which changes with every
release. It is read from the homepage HTML (`be.wizzair.com/29.33.0` on
2026-12-25). `wizzair.com/buildnumber`, used by older tools, now returns HTML.

| Purpose | Endpoint | Works? | Notes |
|---|---|---|---|
| Route map | `GET https://be.wizzair.com/{version}/Api/asset/map?languageCode=en-gb` | ✅ | 202 airports with coordinates, country, metropolitan area code (`mac`, e.g. MIL), and connections with `isDirectFlight`. BGY: 19 direct, MXP: 58. |
| Timetable | `POST .../Api/search/timetable` | ✅ | Cheapest price **per day** for a route over a date range, plus the departure times of every flight that day. **At most 2 legs per request** (outbound + return); more gives `FlightCount_MustBe_OneOrTwo`. |
| Flight search | `POST .../Api/search/search` | ❌ | `429` with an `x-kpsdk-ct` header: **Kasada bot protection**. Also with cookies from the homepage. Not used, and not to be bypassed. |

Timetable request body:

```json
{"flightList": [
   {"departureStation": "BGY", "arrivalStation": "TIA", "from": "2027-02-14", "to": "2027-02-14"},
   {"departureStation": "TIA", "arrivalStation": "BGY", "from": "2027-02-17", "to": "2027-02-17"}],
 "priceType": "regular", "adultCount": 1, "childCount": 0, "infantCount": 0}
```

Headers needed: a browser `User-Agent`, `Origin: https://wizzair.com`,
`Referer: https://wizzair.com/`.

### Pitfalls found

- **Metropolitan areas:** a query for BGY also returns MXP flights (both are
  MIL), and a query for WAW returns flights for Chopin, Modlin and a fake
  "Warsaw Any" station. Results must be grouped by city and `isFakeStation`
  entries dropped, or the same flight shows up two or three times.
- **Two prices:** `price` (e.g. 18.89) and `originalPrice` (19.99). Not
  confirmed which one the website shows by default.
- **Hour ranges are approximate:** the day's price may belong to a flight
  outside the hour range. In the test run, 10 of 13 trips had flights both
  inside and outside the range.
- Some airport names contain line breaks (`"Palermo (Sicily)\n"`).

## How a search maps to requests

1 (homepage, for the version; cached) + 1 (map; cached long term) + **1 per
destination city** (outbound and return in one timetable request).

Milan, 14 → 17 Feb 2027, out 08–14, min 300 km: 68 destinations, **70 requests,
6.8 s with 3 workers**, slowest 2.2 s, all `200`. 13 round trips. Cheapest:
Tirana €34.98 (BGY→TIA €19.99, TIA→BGY €14.99).

## Checklist (from ANALYSIS.md)

| # | Question | Answer |
|---|---|---|
| 1 | Routes | ✅ Route map with direct flag, coordinates, metropolitan area. |
| 2 | Prices | ⚠️ Cheapest price per day and route only, with the day's departure times. No per-flight price because the flight search is bot-protected. |
| 3 | Booking link | ⚠️ `https://wizzair.com/en-gb/booking/select-flight/{FROM}/{TO}/{out}/{back}/1/0/0/null` opens the flight selection page for the route and dates. In the built-in browser no flights loaded ("No flights on this date", then €0.00), probably because of the same bot protection. **Needs checking in a normal browser.** |
| 4 | Protection | ⚠️ Map and timetable: no blocks in about 80 requests. Flight search: Kasada, blocked. |
| 5 | Cost per search | 1 request per destination. The cheapest operator so far. |
| 6 | Stability | ⬜ The version in the URL changes with every release: the adapter must read it from the homepage each time (or cache it briefly). Re-run around 2026-12-31. |

## Consequences for the design

- **Price precision:** Wizz Air results are "from €X that day". The UI should
  say so, and say when the hour range can't be guaranteed ("flights at 08:55,
  13:00, 21:45; price may be for a flight outside your hours").
- **P4, request budget:** very cheap, 1 request per destination.
- **R2/R4, hubs and cities:** use the `mac` code and drop fake stations when
  grouping airports into cities.
- **L1, terms of use:** Wizz Air protects its flight search on purpose. Using
  the timetable is a grey area worth checking before going public.

## Still to do

- Check the booking link and the `price` vs `originalPrice` question in a
  normal browser.
- Run the spike from the Raspberry Pi (I3).
- Stability re-run in a week (checklist item 6).
- Check Wizz Air's terms of use on automated access (L1).
