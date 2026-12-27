# Spike — Volotea

**Verdict: ⏸️ postpone.** Volotea's route network is open, but its prices for a
date come only from an API that needs an **app ID and key built into Volotea's
website code**. Using another company's embedded key is the same problem that
stopped [Italo](../italo/README.md), so Volotea is left out until an official
or partner access exists. The site and API also sit behind **Imperva
Incapsula** bot protection.

Checked on 2026-12-27 in the built-in browser and with 4 plain requests from a
Mac on a home connection. No search script, no saved fixtures.

## What was found

| Source | What it gives | Usable? |
|---|---|---|
| Station list `https://json.volotea.com/dist/stations/stations.json` (~0.9 MB) | All 277 airports with coordinates and, per airport, its routes (`Markets`): direct or connection, first and last flight date, operating carrier, and a cheapest "from" price per route **with no date** | ✅ Open, no key, no challenge. Good as the route network. |
| Price cache `POST https://api.volotea.com/voe/price/v1/Cache/getminprice` (and `GET .../Cache/MinPrice`) | Cheapest prices per market and period, used by the site's fare widgets | ❌ Needs `AppId` + `AppKey` (sent as `x-api-key`) from the website's environment script. Without it: **401**. Not tested with the key. |
| Flight search (`flights`, `day`, `dayrange` in the site code) | Real fares per flight | ❌ Not tested: same API host, same key, plus a session. |
| `api.volotea.com` host | — | ⚠️ Answers through Imperva (`X-CDN: Imperva`, `visid_incap_*` cookies). A plain request was not challenged, but heavier use may be. |

## Network from Italy (from the station list)

- 26 Italian airports, **179 direct routes** from Italy, **78 domestic**.
- Busiest: Olbia 27 routes, Venice 18, Verona 17, Naples 16, Bari 15,
  Florence 14, Palermo 11.
- From Milan only 8 routes (Linate 1, Malpensa 2, Bergamo 5), so Volotea
  matters mostly for searches from Venice, Verona, Naples, Bari, Florence,
  Palermo and the islands.
- Cheapest "from" prices in the list start at **€24** (for example Venice →
  Naples, Venice → Olbia, Naples → Palermo).

## Options for later

1. **Partner access:** Volotea has a travel agencies portal
   (`/it/travel-agencies/`). Ask whether an affiliate or partner API exists.
   The only clean way to real prices.
2. **Show Volotea without dated prices:** use the station list for routes and
   its undated "from" price ("Volotea flies here, from €24 · check dates on
   Volotea"). Cheap, but the price may not exist on the searched dates, so it
   could mislead. Low value.
