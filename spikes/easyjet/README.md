# Spike S3 — easyJet

**Verdict: ✅ keep.** Better than expected. easyJet's public route map page and
a fares endpoint give routes and **a price for every flight**, over plain HTTP,
with no key, cookie or headless browser. No bot protection was hit.

Tested on 2026-12-25 from a Mac on a home connection (not yet from the Pi).
Throwaway code: [spike.py](spike.py). Saved responses: [fixtures/](fixtures/).

```bash
python3 spike.py --from MXP,LIN --out 2027-02-14 --back 2027-02-17 --out-hours 08:00-14:00 --min-km 300 --max 10
```

## Endpoints

| Purpose | Endpoint | Notes |
|---|---|---|
| Routes | `GET https://www.easyjet.com/en/routemap` (HTML page) | Embeds a JSON list of **167 airports** with name, coordinates and direct destinations (`dests`). MXP: 74, LIN: 21. easyJet does not fly from BGY. The spike extracts the array from the HTML. |
| Fares | `GET https://www.easyjet.com/api/routepricing/v3/searchfares/GetAllFaresByDate?departureAirport=MXP&arrivalAirport=NAP&currency=EUR&departureDateFrom=2027-02-14&departureDateTo=2027-02-14` | **Every flight** on the route in the date range: flight number, departure and arrival time, price. `arrivalAirport` is required, so no "anywhere" search. |

Older endpoints mentioned by other tools (`ejcms/cache15m/api/routedates`,
`ejavailability/api/v76`) now return `404`.

### Pitfalls found

- **Currency conversion:** with `currency=EUR`, flights leaving a non-euro
  country come back with odd amounts (BRS→MXP €28.83, SSH→MXP €35.04), while
  flights from Milan end in .49 or .99. They are probably converted from GBP
  or another currency. The
  price on the booking site may differ slightly.
- **Route map from HTML:** the routes come from a page, not an API. If the page
  layout changes, extraction breaks. It only needs to run when the route
  network is refreshed (monthly).
- `outboundPrice` and `returnPrice` came back equal in every response seen.
  The spike uses `outboundPrice`.

## How a search maps to requests

1 (route map, cached long term) + 2 per route (outbound and return).

Milan (MXP + LIN), 14 → 17 Feb 2027, out 08–14, min 300 km: 94 routes,
**114 requests, 9.4 s with 5 workers**, slowest 2.3 s, all `200`. 16 round
trips. Cheapest: Naples €41.48 (MXP→NAP 12:25 €21.49, NAP→MXP 07:00 €19.99).
The return is only searched when an outbound flight exists, which saves
requests.

The spike pairs each home airport with itself (out and back from MXP, or from
LIN). The app should also try mixed pairs (out MXP, back LIN), which costs a
few more requests.

## Checklist (from ANALYSIS.md)

| # | Question | Answer |
|---|---|---|
| 1 | Routes | ✅ Route map page, with coordinates. |
| 2 | Prices | ✅ Price per flight for a route and date, so **hour ranges are exact**. |
| 3 | Booking link | ⚠️ `https://www.easyjet.com/deeplink?lang=EN&dep=MXP&dest=NAP&dd=2027-02-14&rd=2027-02-17&apax=1&cpax=0&ipax=0&isOneWay=off&SearchFrom=SearchPod` opens the "Pick flights" page for that route. easyJet first shows a "You've arrived via one of our trusted partners" step with a Continue button, which looks like a security check, so I didn't click through it and didn't see the flights. `/en/buy/flights?...` without `deeplink` is rejected. The `/en` site is the UK site (prices in GBP); a euro market (e.g. `lang=IT`) is still to be tried. |
| 4 | Protection | ✅ About 120 requests, 5 in parallel: no errors, no blocks. |
| 5 | Cost per search | 2 requests per route. 94 routes ≈ 9 s. |
| 6 | Stability | ⬜ Re-run around 2026-12-31. The route map extraction is the most fragile part. |

## Consequences for the design

- **D5, headless browser:** not needed for easyJet. With Italo postponed,
  **no operator needs Playwright**. D5 can be closed: no headless browser in v1.
- **P4, request budget:** like FlixBus, 2 requests per route, but faster.
  Fine without a cap for Milan.
- **Currency:** show the EUR price easyJet returns, and note that the
  operator's site may show a slightly different amount for flights leaving
  non-euro countries.

## Still to do

- Check the booking link in a normal browser, including a euro market.
- Run the spike from the Raspberry Pi (I3).
- Stability re-run in a week (checklist item 6).
- Check easyJet's terms of use on automated access (L1).
