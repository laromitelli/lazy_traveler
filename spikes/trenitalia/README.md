# Spike S4 — Trenitalia

**Verdict: ✅ keep, with two limits.** Trenitalia's unofficial JSON endpoints
give live prices for direct trains over plain HTTP, with no key or headless
browser. But:

1. there is **no "reachable destinations" endpoint**: the route network has to
   be discovered by probing a list of candidate cities;
2. there is **no simple booking deep link**: the website passes the search to
   the booking page in the background, not in the URL.

Tested on 2026-12-25 from a Mac on a home connection (not yet from the Pi).
Throwaway code: [spike.py](spike.py). Saved responses: [fixtures/](fixtures/).

```bash
python3 spike.py --out 2027-02-13 --back 2027-02-16 --max 10
```

## Endpoints

Base: `https://www.lefrecce.it/Channels.Website.BFF.WEB/website`

| Purpose | Endpoint | Notes |
|---|---|---|
| Station lookup | `GET /locations/search?name=Milano&limit=10` | Returns ids, names, time zone. **City-level ids exist**: "Milano ( Tutte Le Stazioni )" (`multistation: true`) covers Centrale, Garibaldi, Rogoredo, ... No coordinates. |
| Search, one pair and date | `POST /ticket/solutions` with a JSON body (see below) | **10 solutions per request**; page with `offset`. `departureTime` sets the earliest departure, so the start of the hour range is applied by the server. |

```json
{"departureLocationId": 830001650, "arrivalLocationId": 830008349,
 "departureTime": "2027-02-14T08:00:00.000", "adults": 1, "children": 0,
 "criteria": {"frecceOnly": false, "regionalOnly": false, "intercityOnly": false,
              "tourismOnly": false, "noChanges": true, "order": "DEPARTURE_DATE",
              "offset": 0, "limit": 10},
 "advancedSearchRequest": {"bestFare": false, "bikeFilter": false}}
```

`limit` above 10 is ignored. Each solution has origin and destination
station, departure/arrival time with time zone, duration, status, trains
(category: Frecciarossa, Intercity, Regionale Veloce, ...), nodes (legs) and
price in EUR.

### Pitfalls found

- **`noChanges: true` is not enough:** train + FrecciaLink bus combinations
  still come back (Milano → Matera via Salerno). Direct = **one node**.
- **Status:** besides `SALEABLE` there are `INHIBITED` (not on sale online,
  no price) and `SOLD_OUT`. On Sunday 14 Feb 2027 many long-distance trains
  were `INHIBITED`; on Saturday 13 Feb most were on sale.
- **Some trains have no price** yet (e.g. an Intercity weeks before sales open).
- **Results are not strictly ordered:** after the last train of the day, trains
  of the next day can appear. Filter by date, don't stop at the first
  out-of-range time.
- **Lookup by name is unreliable:** "Verona" returns VERONA AEROPORTO, "La
  Spezia" a bus stop, "Pescara" its airport, "Nizza" Nizza di Sicilia. Searching
  with those ids gives `400 Bad Request`. **Station ids must be stored by hand**
  in our city table (R2).

## How a search maps to requests

- **Route network (cached long term):** 1 lookup per candidate city (stored by
  hand in the app) + 1 probe search per candidate.
- **Per search:** for each direct destination, outbound pages + return pages.
  A full day Milano → Roma is about 7 pages; an hour range needs fewer.

Milan, 30 candidate cities:

| Run | Destinations | Price requests | Wall time (5 workers) | Round trips |
|---|---|---|---|---|
| 14 → 17 Feb, out 08–14, min 300 km | 12 direct of 15 | 32 | 34 s | 3 (many trains `INHIBITED`) |
| 13 → 16 Feb, no limits | 24 direct of 29 | 128 | 84 s | 23 |

Slowest request: 12.8 s. No blocks in about 400 requests; the only errors were
the `400`s from wrong station ids.

## Checklist (from ANALYSIS.md)

| # | Question | Answer |
|---|---|---|
| 1 | Routes | ⚠️ No endpoint. Discovery by probing candidate cities, cached and refreshed monthly. |
| 2 | Prices | ✅ All direct trains for a pair and date, with live prices. 10 per page, start time applied server-side. No "anywhere" search. |
| 3 | Booking link | ⚠️ Not found. The Trenitalia site sends the search to `lefrecce.it/Channels.Website.WEB/#/search-results?handoff=true` without route or date in the URL. Fallback: link to trenitalia.com and show train number, stations and time so the user can find it. To investigate later: reproducing the handoff form from our page. |
| 4 | Protection | ✅ Plain HTTP works. About 400 requests, 5 in parallel: no blocks. |
| 5 | Cost per search | 2–8 requests per destination, depending on the hour range. Slower than FlixBus (up to 13 s per request). |
| 6 | Stability | ⬜ Run again around 2026-12-31 and compare with the fixtures. |

## Consequences for the design

- **N2, route network:** Trenitalia discovery is "probe each candidate city".
  The candidate list comes from our city table (Italian cities plus the
  international ones Trenitalia serves: Paris, Zurich, Geneva, Basel).
- **R2, hubs:** store the Trenitalia **city-level id** ("Tutte le stazioni")
  where it exists, otherwise the main station id, by hand.
- **P4, request budget:** paging makes Trenitalia expensive. Use the hour
  range start, stop paging past the range end, and cap pages per pair.
- **P5, price cache:** cache per (from, to, date, hour range).
- **Transport type:** FrecciaLink legs are buses; solutions containing them are
  not direct trains and are dropped.

## Still to do

- Run the spike from the Raspberry Pi (I3).
- Stability re-run in a week (checklist item 6).
- Look into the booking handoff (deep link).
- Check Trenitalia's terms of use on automated access (L1).
