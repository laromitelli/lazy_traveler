# Operator spikes — summary (S7)

Phase 1 of [ANALYSIS.md](../docs/ANALYSIS.md): can each operator's data be
fetched reliably? Tested 24–25 December 2026 from a Mac on a home connection,
with a search from **Milan, 14 → 17 February 2027** (Trenitalia also
13 → 16 February). Each folder has the throwaway script, the saved responses
(fixtures for future tests) and the detailed findings.

**Exit criterion met:** Ryanair, plus a train operator (Trenitalia), plus a bus
operator (FlixBus) work over plain HTTP. **v1 has five operators**; Italo is
postponed. No operator needs a headless browser (D5 closed).

## At a glance

| Operator | Verdict | Routes | Prices | Hour range | Booking link | Requests per search* | Time* |
|---|---|---|---|---|---|---|---|
| [Ryanair](ryanair/README.md) | ✅ keep | API, with coordinates | Cheapest per destination per day, **all destinations in 1 request** | Applied by Ryanair | ✅ checked | 42 | ~20 s sequential |
| [easyJet](easyjet/README.md) | ✅ keep | Route map page (HTML) | Every flight, per route | Exact (per flight) | ⚠️ partner check page, not clicked | 114 | 9 s |
| [FlixBus](flixbus/README.md) | ✅ keep | API, with direct flag and popularity | Every ride, per city pair | Exact (per ride) | ✅ checked (`shop.flixbus.ie`) | 82 for 40 destinations | 25 s |
| [Trenitalia](trenitalia/README.md) | ✅ keep, limited | ❌ none: probe candidate cities | Every train, per pair, 10 per page | Start applied by Trenitalia | ❌ none found | 128 for 24 destinations | 84 s |
| [Wizz Air](wizzair/README.md) | 🟨 keep, less precise | API, with metro areas | **Cheapest per day only** (flight search is bot-protected) | Approximate | ⚠️ not verified | 70 | 7 s |
| [Italo](italo/README.md) | ⏸️ postponed | — | ❌ API needs embedded credentials; site is bot-protected | — | Search page only | — | — |
| [Volotea](volotea/README.md) (2026-12-27) | ⏸️ postponed | ✅ open station list, with undated "from" prices | ❌ API needs an app key embedded in the website; Imperva bot protection | — | — | — | — |
| [Vueling](vueling/README.md) (2026-12-27) | ❌ dropped | ✅ open station list | ❌ Akamai bot protection: 403 to plain requests | — | — | — | — |

\* Milan, one search, 3–5 requests in parallel, no route cache. With the route
network cached, each operator needs 1–2 fewer requests.

No operator blocked us: about 900 requests in total, all errors explained
(wrong station ids, Wizz Air's protected search).

## How each operator fits the search

| Operator | Destination discovery | Price requests per search | Pairs by |
|---|---|---|---|
| Ryanair | routes per airport (cached) | 1 per home airport (out) + 1 per destination country and home airport (return) | Ryanair city code |
| easyJet | route map page (cached) | 2 per route | airport → our city |
| FlixBus | reachable cities, `interconnection: false` (cached) | 2 per destination, **needs a cap** (239 qualify from Milan) | FlixBus city UUID |
| Trenitalia | probe search per candidate city (cached) | 1–8 per direction per destination (paging) | Trenitalia city id ("Tutte le stazioni") |
| Wizz Air | route map (cached) | 1 per destination (out + return together) | metropolitan area code |

## Price meaning per operator

The UI must not present all prices the same way:

| Operator | What the price is | Notes |
|---|---|---|
| Ryanair | The cheapest flight in the hour range | Per passenger, EUR |
| easyJet | That flight's price | Non-euro departures converted (odd amounts) |
| FlixBus | That ride's price | **+ €1.39 booking fee** per booking |
| Trenitalia | That train's price | `INHIBITED` / `SOLD_OUT` trains have none |
| Wizz Air | "From €X" that day | May be a flight outside the hour range |

## What this changes in the design

- **Reference data is the core (R1–R5).** Our own city table must map each city
  to: IATA codes (Ryanair, easyJet, Wizz Air), the FlixBus city UUID, and a
  **hand-picked Trenitalia id**. Lookup by name picked wrong places (Verona →
  airport, La Spezia → bus stop). Operators also disagree on cities: Ryanair
  puts BGY in Bergamo; Wizz Air groups BGY and MXP as MIL.
- **Route network (N1–N4):** four operators have a route source; Trenitalia
  needs probing a candidate list. All cached long term, refreshed monthly.
- **Request budget (P4):** FlixBus and Trenitalia need caps (popularity,
  indicative price, pages per pair). Ryanair, Wizz Air and easyJet are cheap.
- **Streaming results (D6):** slow operators (Trenitalia up to 13 s per
  request) make it essential to show results as they arrive.
- **Mixed legs:** works for every operator. easyJet and Ryanair need the
  return searched against every home airport, not just the outbound one.
- **Transport types:** FlixTrain counts as train. Trenitalia FrecciaLink legs
  are buses, so solutions with them are not direct trains.
- **Overnight trips:** buses and night trains arrive the next day; the UI and
  the hour filters must handle it.

## Still open from Phase 1

| Task | Operators |
|---|---|
| Run the spikes from the Raspberry Pi (I3) | all five |
| Re-run around 2026-12-31 and compare with fixtures (checklist item 6) | all five |
| Check the booking link in a normal browser | Wizz Air, easyJet (euro market) |
| Find a deep link for Trenitalia (the website's background handoff) | Trenitalia |
| Confirm which Wizz Air price the site shows (`price` vs `originalPrice`) | Wizz Air |
| Terms of use review (L1), partner access for Italo (L3) | all six |
