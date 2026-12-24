# Spike S1 — Ryanair

**Verdict: ✅ keep.** Ryanair's unofficial endpoints give everything Lazy
Traveler needs, over plain HTTP, with no key, cookie or headless browser.
A full round-trip search from Milan takes about 40–60 requests.

Tested on 2026-12-24 from a Mac on a home connection (not yet from the Pi).
Throwaway code: [spike.py](spike.py). Saved responses: [fixtures/](fixtures/).

```bash
python3 spike.py --from BGY,MXP --out 2027-02-14 --back 2027-02-17 --out-hours 08:00-14:00 --min-km 300 --max 10
```

## Endpoints

| Purpose | Endpoint | Notes |
|---|---|---|
| Routes from an airport | `GET https://www.ryanair.com/api/views/locate/searchWidget/routes/en/airport/{IATA}` | 110 destinations from BGY, 51 from MXP. Each has city code and name, country, **coordinates**, **time zone**, `seasonal` flag. |
| All active airports | `GET https://www.ryanair.com/api/views/locate/5/airports/en/active` | 224 airports, same fields. A good seed for the city/hub table (R3). |
| Cheapest fares, one way | `GET https://services-api.ryanair.com/farfnd/v4/oneWayFares` | See parameters below. **One fare per destination airport**: the cheapest flight that day, not every flight. |
| Cheapest round trip | `GET .../farfnd/v4/roundTripFares` | Works, but both legs use the same airport pair, so it can't mix airports (out from MXP, back to BGY). Not needed. |
| Cheapest per day, one route | `GET .../farfnd/v4/oneWayFares/{FROM}/{TO}/cheapestPerDay?outboundMonthOfDate=YYYY-MM-01&currency=EUR` | A whole month for one route in one call. Useful later for flexible dates. |
| Full availability | `GET https://www.ryanair.com/api/booking/v4/...` | **Blocked** (`409 Availability declined`). Not needed. |

### `oneWayFares` parameters

| Parameter | Example | Notes |
|---|---|---|
| `departureAirportIataCode` | `BGY` | One airport only. Repeating it or using a comma returns nothing. |
| `departureCountryCode` | `es` | **Accepted instead of an airport**: all airports of that country. |
| `arrivalAirportIataCode` | `BGY` | Needs a departure filter too ("Any departure filter has to be provided"). |
| `outboundDepartureDateFrom` / `To` | `2027-02-14` | Same date for both. |
| `outboundDepartureTimeFrom` / `To` | `08:00` / `14:00` | **Hour range is applied by the server.** Checked: all results fell in the range. |
| `currency` | `EUR` | Prices come back in EUR. |
| `market`, `language`, `adultPaxCount` | `en-gb`, `en`, `1` | |

Each fare has: flight number, departure and arrival airport (with city), local
departure and arrival time, price, previous price, and `priceUpdated` (when
Ryanair last updated that price).

## How a search maps to requests

For a home city with *H* airports and destinations in *C* countries:

1. **Routes:** *H* requests. Cached long term (route network).
2. **Outbound:** *H* requests: `oneWayFares` from each home airport, with the
   outbound hour range. Returns the cheapest fare to every destination at once.
3. **Return:** *C* × *H* requests: `oneWayFares` with `departureCountryCode` +
   `arrivalAirportIataCode` (a home airport), with the return hour range.
4. Pair by destination **city** (Ryanair city codes group STN and LTN as London),
   cheapest outbound + cheapest return, sort by total.

Milan (BGY + MXP), 14 → 17 Feb 2027: 2 + 2 + 19 × 2 = **42 requests**,
30 round trips found. With no distance limit: about 60 requests.

Mixing airports works: e.g. Palermo, out MXP→PMO €15.00, back PMO→BGY €14.99.

## Checklist (from ANALYSIS.md)

| # | Question | Answer |
|---|---|---|
| 1 | Routes | ✅ Routes endpoint, with coordinates and time zones. |
| 2 | Prices | ✅ Cheapest fare per destination for a date, hour range applied server-side. One fare per destination, not all flights, which is all we need. |
| 3 | Booking link | ✅ `https://www.ryanair.com/gb/en/trip/flights/select?adults=1&teens=0&children=0&infants=0&dateOut=2027-02-14&isConnectedFlight=false&isReturn=false&discount=0&originIata=BGY&destinationIata=MAN` opens the flight selection page on that route and date. Checked in a browser: it showed FR 3217, 09:55 → 11:10, €14.99, the same as the API. |
| 4 | Protection | ✅ Plain HTTP works, even without a browser User-Agent. About 200 requests in a few minutes, up to 5 in parallel: no errors, no blocks. Booking availability API is blocked, but not needed. |
| 5 | Cost per search | 40–60 requests from Milan. Some take up to 7 s. Sequential: 20–60 s; 5 in parallel: about 3× faster. **Requests must run in parallel.** |
| 6 | Stability | ⬜ Run again around 2026-12-31 and compare with the fixtures. |

## Consequences for the design

- **P4, request budget:** about 5 parallel requests per operator looks safe;
  watch for 429/403 responses in the live check.
- **P5, price cache:** cache by (from, to-country or to-airport, date, hour
  range). `priceUpdated` shows how fresh Ryanair's own price is.
- **R3, reference data:** the active airports endpoint gives coordinates and
  time zones for all Ryanair airports.
- **R4, city grouping:** Ryanair puts BGY in the city "Bergamo", not "Milan".
  Our own city table must decide that, not the operator's.
- **Time zones:** times are local to each airport. Arrival after midnight
  (BRI→MXP 23:05 → 00:45) must be handled.

## Still to do

- Run the spike from the Raspberry Pi (I3).
- Stability re-run in a week (checklist item 6).
- Check Ryanair's terms of use on automated access (L1).
