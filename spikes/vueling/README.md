# Spike — Vueling

**Verdict: ❌ drop.** Vueling's price API is behind **Akamai** bot protection: a
plain request from the Mac got **403 Access Denied**. Getting past bot
protection is not something this project does, so Vueling is out unless an
official or partner access appears.

Checked on 2026-12-27 in the built-in browser and with 2 plain requests from a
Mac on a home connection. No search script, no saved fixtures.

## What was found

| Source | What it gives | Usable? |
|---|---|---|
| Station list `https://static.vueling.com/corporativeCMS/Stations/it-IT.json` (~2.5 MB) | 125 airports, each with its routes and a flag for connecting (not direct) routes | ✅ Open, no key. |
| Best prices `GET https://apiw.vueling.com/api/v1/bestPrices?originCode=…&destinationCodes=…&months=…&startDate=…&currencyCode=EUR` | Cheapest prices from one airport to several destinations over some months (the site's offer cards) | ❌ **403 from Akamai** to a plain request. In the browser it works only after Akamai's own scripts have run (`/resources/<hash>` and scrambled paths on www.vueling.com). |
| Date-picker prices (a price under each day, Florence → Barcelona) | Cheapest fare per day | ❌ Same API host; not isolated, not tested. |
| `https://ams.vueling.com/asm/v1/Auth`, `/Session` | A session token for the booking flow | Not tested. |

## Network from Italy (from the station list)

- 15 Italian airports, **82 direct routes** from Italy, **only 2 domestic**:
  Vueling from Italy is mostly flights to Spain (Barcelona hub) and a few other
  European cities.
- Busiest: Florence 10 routes, Milan 8 (all airports) and Malpensa 7, Rome
  Fiumicino 7, Naples 6, Turin 6, Venice 6, Bologna 5.
- Many of these routes are also flown by Ryanair, easyJet or Wizz Air, which the
  app already has.

## Options for later

1. **Partner access** (IAG / Vueling affiliates). The only clean way.
2. Nothing else: without prices, Vueling adds little over the airlines the app
   already has.
