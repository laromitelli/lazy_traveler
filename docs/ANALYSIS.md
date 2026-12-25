# Lazy Traveler — Pre-coding analysis

This document lists everything that has to be decided, verified or prepared
**before writing the application code**. It builds on [SCENARIO.md](SCENARIO.md).

Each item has an ID so it can be tracked (e.g. as a GitHub issue) and a status:
⬜ to do · 🟨 in progress · ✅ done.

The work is ordered so that the riskiest unknowns are settled first. Phase 1
(operator feasibility) can change the scope of everything else: if an operator
cannot be reached reliably, it is dropped or postponed before any design is
built around it.

---

## Phase 0 — Decisions to take

Choices that shape the rest of the work. Each has a recommendation to confirm
or change.

| ID | Decision | Recommendation | Status |
|---|---|---|---|
| D1 | Backend language and framework | **Python + FastAPI**. Most of the existing operator clients (ryanair-py, Flyan, flywizz) are Python, async HTTP suits the fan-out of requests, and it runs well on a Pi. | ✅ |
| D2 | Frontend approach | **Server-rendered HTML + a little JS (e.g. HTMX)**, no SPA build chain. One form and one results list; keeps the Pi light. | ✅ |
| D3 | Database | **SQLite**: city table, hubs, route network, price cache. One file, no server, enough for one Pi. | ✅ |
| D4 | Price cache store | SQLite table with a TTL to start; Redis only if it proves too slow. | ✅ |
| D5 | Headless browser (needed for easyJet, Italo) | **No headless browser in v1.** Spike S3 found plain HTTP endpoints for easyJet, and Italo is postponed (S5), so none of the kept operators needs one. | ✅ |
| D6 | Search execution | **Synchronous with streaming results**: the page shows trips as operators answer, rather than waiting for the slowest one. Alternative: background job + polling. | ✅ |
| D7 | Packaging and deployment | **systemd service + Python virtual environment** on the Pi, like the existing `capiamo` service (changed from Docker Compose on 2026-12-25: Docker's firewall rules could interfere with the copycat bot's policy routing on the same Pi; see [INFRA.md](INFRA.md)). Moving to phase 2 is clone + venv + one unit file. | ✅ |
| D8 | Public exposure (phase 2) | **Cloudflare Tunnel** (no open ports at home, free HTTPS) or a reverse proxy (Caddy) with port forwarding and dynamic DNS. | ✅ |
| D9 | Geographic scope of the city table | Start with **Italy + main European destinations** served by the six operators from Italian cities. **Starting cities:** the Italian comuni capoluogo served by Trenitalia (see [REFERENCE_DATA.md](REFERENCE_DATA.md)). | ✅ |
| D10 | Language of the UI | **English** only. City names in English (e.g. Milan, Rome), with local names accepted in the autocomplete (Milano, Roma). | ✅ |

---

## Phase 1 — Operator feasibility spikes

For each operator, a small throwaway script (not app code) that proves the data
can be fetched from the Raspberry Pi's network. **This is the main risk of the
project**: every endpoint is unofficial.

Each spike must answer the same checklist:

1. **Routes:** can we get the destinations reachable directly from a hub?
2. **Prices:** can we get price, departure and arrival times for a hub pair and
   a date? For a whole month in one call?
3. **Booking link:** can we build a deep link that opens the operator's site on
   that exact trip (or at least the search for that route and date)?
4. **Protection:** does it work with plain HTTP from the Pi's home IP? Does it
   need headers, cookies, a session token, a headless browser? Does it get
   blocked after N requests?
5. **Cost per search:** how many requests does one search from one city need?
6. **Stability:** test again a week later. Did anything change (URL version,
   response format)?

| ID | Operator | Expected approach | Status |
|---|---|---|---|
| S1 | Ryanair | `farfnd` fare finder: cheapest fares from an airport to all destinations, plus routes endpoint. Start here: lowest risk, highest value. **Keep**: see [spikes/ryanair](../spikes/ryanair/README.md). Still to do: re-run from the Pi and after a week. | 🟨 |
| S2 | Wizz Air | `be.wizzair.com` route map + timetable/fare chart. Check how to find the current API version and whether bot protection blocks plain HTTP. **Keep, with reduced precision**: see [spikes/wizzair](../spikes/wizzair/README.md). Map and timetable work; the flight search is bot-protected (Kasada), so only the cheapest price per day is available. Still to do: check the booking link in a normal browser, re-run from the Pi and after a week. | 🟨 |
| S3 | easyJet | Find the requests the website makes (browser dev tools). If none is usable, try Playwright. Decide whether to keep it in v1. **Keep**: see [spikes/easyjet](../spikes/easyjet/README.md). Route map page + fares endpoint give a price per flight over plain HTTP; no headless browser needed. Still to do: check the booking link in a normal browser, re-run from the Pi and after a week. | 🟨 |
| S4 | Trenitalia | `lefrecce.it` station search + `solutions` endpoint. Check that prices are returned for a pair and date. **Keep**: see [spikes/trenitalia](../spikes/trenitalia/README.md). No route endpoint (probe candidate cities), no simple booking deep link, station ids must be stored by hand. Still to do: re-run from the Pi and after a week. | 🟨 |
| S5 | Italo | Find the requests italotreno.com makes. Otherwise Playwright. Decide whether to keep it in v1. **Postpone**: see [spikes/italo](../spikes/italo/README.md). The price API needs a login with credentials embedded in Italo's web client, and the booking site is bot-protected. Out of v1 unless partner access is found (L3). | ✅ |
| S6 | FlixBus | `global.api.flixbus.com` station autocomplete + `search/service/v4/search`. Check route discovery (which cities are reachable from a stop). **Keep**: see [spikes/flixbus](../spikes/flixbus/README.md). Needs a destination budget (2 requests per destination). Still to do: re-run from the Pi and after a week. | 🟨 |
| S7 | All | Write a one-page summary per operator: endpoints, parameters, sample responses (saved as fixtures for tests), limits found, verdict (keep / postpone / drop). **Done**: per-operator findings in each `spikes/<operator>/README.md`, overview in [spikes/README.md](../spikes/README.md). Exit criterion met; v1 has five operators. | ✅ |

**Exit criterion for phase 1:** at least Ryanair plus one train and one bus
operator work reliably from the Pi. If not, the scope is reconsidered before
going on.

---

## Phase 2 — Legal and terms of use

| ID | Task | Status |
|---|---|---|
| L1 | Read the terms of use of each operator's website on automated access, scraping, and linking. Note what each one says. | ⬜ |
| L2 | Decide what is acceptable for phase 1 (private use on the home network) versus phase 2 (public site). | ⬜ |
| L3 | Check whether affiliate or partner programs exist (e.g. airline or FlixBus affiliates) that would give official data access or legitimise deep links. **Includes asking Italo** (travel agency portal italoagenzie.it) about partner access, the only clean way to add Italo (S5). | ⬜ |
| L4 | Public site only: privacy notice, cookie policy (ideally no tracking cookies at all), disclaimer that prices are indicative and set by the operators. | ⬜ |

---

## Phase 3 — Reference data

| ID | Task | Status |
|---|---|---|
| R1 | Define the **city table schema**: id, English name, local name and aliases (e.g. Milan / Milano), country, latitude/longitude, time zone. **Designed** in [REFERENCE_DATA.md](REFERENCE_DATA.md). | 🟨 |
| R2 | Define the **hub schema**: id, city, type (airport / station / bus stop), name, coordinates, and the code each operator uses for it (IATA, Trenitalia station id, Italo station code, FlixBus city/stop id). **Designed** in [REFERENCE_DATA.md](REFERENCE_DATA.md). | 🟨 |
| R3 | Choose a source for airports (e.g. OurAirports open data) and for stations/stops (operator station lists from the spikes). **Designed** in [REFERENCE_DATA.md](REFERENCE_DATA.md). | 🟨 |
| R4 | Define how hubs are assigned to cities, including edge cases: BGY "Milan Bergamo" belongs to Milan or Bergamo? Treviso for Venice? Write the rule (e.g. operator naming + max distance) and a manual override list. **Designed** in [REFERENCE_DATA.md](REFERENCE_DATA.md). | 🟨 |
| R5 | Build the first version of the table for the scope chosen in D9, and check it by hand for the main cities. **Built**: [data/README.md](../data/README.md), report in [data/REVIEW.md](../data/REVIEW.md). 105 starting cities. | 🟨 |
| R6 | Choose how distance is computed for the minimum distance filter: straight line (haversine) between **city** coordinates. **Designed** in [REFERENCE_DATA.md](REFERENCE_DATA.md). | 🟨 |

---

## Phase 4 — Route network design

| ID | Task | Status |
|---|---|---|
| N1 | Define the **route schema**: from hub, to hub, operator, transport type, last seen, first seen. **Designed** in [ROUTE_NETWORK.md](ROUTE_NETWORK.md). | 🟨 |
| N2 | For each operator, describe how its routes are discovered (from spike results). For trains and buses, compare operator endpoints vs public GTFS data vs a curated list. **Designed** in [ROUTE_NETWORK.md](ROUTE_NETWORK.md). | 🟨 |
| N3 | Define the refresh job: how often (monthly default), how routes that disappear are handled (keep for a while, then remove), and how a failed refresh is reported. **Designed** in [ROUTE_NETWORK.md](ROUTE_NETWORK.md). | 🟨 |
| N4 | Estimate the size of the network for the chosen scope (number of hubs × routes) to check it fits comfortably in SQLite on the Pi. **Designed** in [ROUTE_NETWORK.md](ROUTE_NETWORK.md). | 🟨 |

---

## Phase 5 — Search and pricing design

| ID | Task | Status |
|---|---|---|
| P1 | Define the **provider adapter interface**: `routes(hub)`, `prices(from_hub, to_hub, date)` (and a batch/"anywhere" variant where supported), common result model, error types (blocked, timeout, changed format). **Designed** in [SEARCH.md](SEARCH.md). | 🟨 |
| P2 | Define the **common connection model**: operator, type, from/to hub, departure/arrival with time zone, duration, price in EUR, booking link, fetched-at time. **Designed** in [SEARCH.md](SEARCH.md). | 🟨 |
| P3 | Define the **search algorithm** step by step: hubs of the city → reachable destinations (route network) → distance filter → price requests (outbound + return) → hour filters → per destination, cheapest outbound + cheapest return → sort by total → top *max results*. **Designed** in [SEARCH.md](SEARCH.md). | 🟨 |
| P4 | Define the **request budget** per search and per operator (concurrency, rate limit, timeouts), based on the spike results. Decide what happens when a search would exceed it (e.g. prioritise closer or more popular destinations). **Designed** in [SEARCH.md](SEARCH.md). | 🟨 |
| P5 | Define the **price cache**: key (operator, from hub, to hub, date), TTL (10–15 min to start), and whether a search can return cached prices while refreshing in the background. **Designed** in [SEARCH.md](SEARCH.md). | 🟨 |
| P6 | Define behaviour when an operator fails: results from the others are still shown, with a notice ("Wizz Air is unavailable right now"). **Designed** in [SEARCH.md](SEARCH.md). | 🟨 |
| P7 | Define input validation rules: return date ≥ departure date, dates not in the past, hour ranges valid, at least one transport type, max results between 1 and the cap (100), minimum distance ≥ 0. **Designed** in [SEARCH.md](SEARCH.md). | 🟨 |
| P8 | Currency: confirm all six operators can return EUR. If some return another currency for some routes (e.g. Wizz Air outside the euro zone), decide how to convert. **Designed** in [SEARCH.md](SEARCH.md). | 🟨 |

---

## Phase 6 — User interface design

| ID | Task | Status |
|---|---|---|
| U1 | Sketch the **search form** (all inputs from SCENARIO, with defaults) on desktop and phone. **Designed** in [UI.md](UI.md). | 🟨 |
| U2 | Sketch the **results list**: one row per round trip, both legs, total price, "price checked N min ago", operator logos/names, link per leg. **Designed** in [UI.md](UI.md). | 🟨 |
| U3 | Define loading, empty ("no trips found, try a smaller minimum distance") and error states, and the per-operator unavailable notice. **Designed** in [UI.md](UI.md). | 🟨 |
| U4 | City autocomplete: search over the city table, matching English and local names and aliases. **Designed** in [UI.md](UI.md). | 🟨 |
| U5 | Decide whether the search is kept in the URL (shareable, bookmarkable results page). Recommended. **Designed** in [UI.md](UI.md). | 🟨 |

---

## Phase 7 — Raspberry Pi and infrastructure

| ID | Task | Status |
|---|---|---|
| I1 | Check the Pi model and RAM. Install a 64-bit OS (Raspberry Pi OS Lite 64-bit). Prefer an SSD over an SD card for the database. **Checked / designed** in [INFRA.md](INFRA.md). | 🟨 |
| I2 | Install Docker and Docker Compose on the Pi. **Checked / designed** in [INFRA.md](INFRA.md). | 🟨 |
| I3 | Check that the operators are reachable from the home connection (done in phase 1 spikes, run from the Pi itself). **Checked / designed** in [INFRA.md](INFRA.md). | 🟨 |
| I4 | Plan backups of the SQLite database (city table and route network are the valuable parts; the price cache is disposable). **Checked / designed** in [INFRA.md](INFRA.md). | 🟨 |
| I5 | Plan logging and basic monitoring: per-operator success rate and latency, so a broken adapter is noticed quickly. **Checked / designed** in [INFRA.md](INFRA.md). | 🟨 |
| I6 | Phase 2 only: domain name, HTTPS, exposure method (D8), rate limiting per visitor, protection against abuse (each visitor search costs many operator requests). **Checked / designed** in [INFRA.md](INFRA.md). | 🟨 |

---

## Phase 8 — Project setup and quality

| ID | Task | Status |
|---|---|---|
| Q1 | Repository layout (backend, providers, frontend templates, reference data, scripts, docs). **Designed** in [PROJECT.md](PROJECT.md). | 🟨 |
| Q2 | Tooling: dependency management (e.g. uv), formatter and linter (ruff), type checking (mypy or pyright). **Designed** in [PROJECT.md](PROJECT.md). | 🟨 |
| Q3 | Test strategy: unit tests for the search algorithm; adapter tests against **saved operator responses** (fixtures from S7), never live in CI; a separate manual/scheduled "live check" per operator. **Designed** in [PROJECT.md](PROJECT.md). | 🟨 |
| Q4 | CI on GitHub Actions: lint, type check, tests (no Docker image: D7). **Designed** in [PROJECT.md](PROJECT.md). | 🟨 |
| Q5 | Configuration: settings via environment variables (cache TTL, request budget, max results cap, enabled operators). **Designed** in [PROJECT.md](PROJECT.md). | 🟨 |
| Q6 | Write the backlog of implementation tasks (GitHub issues) from the outcomes of phases 0–7. **Written** in [BACKLOG.md](BACKLOG.md) (40 tasks, 7 milestones); not yet GitHub issues. | 🟨 |

---

## Suggested order

1. **Phase 0:** confirm D1–D4, D7, D9, D10 (D5, D6, D8 can wait).
2. **Phase 1:** spikes S1 → S6 → S4 → S2 → S5 → S3 (easiest and most valuable
   first), then S7. Run them from the Pi (I1–I3).
3. **Phase 2:** L1–L3 in parallel with the spikes.
4. **Phases 3–6:** reference data, route network, search and UI design, using
   the spike results.
5. **Phases 7–8:** infrastructure and project setup, then the backlog (Q6).
   Coding starts after that.
