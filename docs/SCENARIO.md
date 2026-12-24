# Lazy Traveler — Scenario

## Overview

Lazy Traveler is a web app for finding the **cheapest round trip out of a city**.
You give it a starting city, a departure date and a return date. It searches
planes, trains and buses for direct connections to *any* destination and back.
Trips are listed **from cheapest to most expensive**.

It suits travellers who know when and where they leave from, but not where they
want to go. They want the best deal and let the price pick the destination.
There is **no destination field**.

## Hosting

- **Phase 1:** self-hosted on a Raspberry Pi in the home network.
- **Phase 2:** exposed on the public internet. This needs a domain, HTTPS, and
  basic hardening and rate limiting.

These limits shape the design. It must run on a Raspberry Pi (ARM, little RAM
and CPU), so it should stay lightweight and cache operator results where it can.

## Transport operators

Prices and schedules come straight from the transport companies, through their
public APIs where they exist and by scraping their websites otherwise. The list
of operators lives in a **pluggable provider list**, so new companies can be
added later without changing the rest of the app.

| Type | Operators (initial list) |
|---|---|
| ✈️ Plane | Ryanair, easyJet, Wizz Air |
| 🚆 Train | Trenitalia, Italo |
| 🚌 Bus | FlixBus |

Each provider is an adapter with the same interface: given a starting city and a
date, it returns the direct connections it offers, with price, times and a link
to the booking page. Adding an operator means writing one new adapter.

### Data access per operator

None of the six operators publishes an official public API for prices. Each
adapter has to use the undocumented JSON endpoints behind the operator's website
or app, or scrape the website itself. Researched December 2026:

| Operator | Access | "Anywhere" search? | Notes |
|---|---|---|---|
| Ryanair | Unofficial JSON (`services-api.ryanair.com/farfnd/...`), no key | **Yes**: the fare finder returns the cheapest fare from an airport to all its destinations | The easiest. Open source clients exist (ryanair-py, Flyan, 2BAD/ryanair). Booking availability endpoints are IP-restricted. |
| Wizz Air | Unofficial JSON (`be.wizzair.com/<version>/Api/...`: route map, timetable, fare chart) | Partly: route map lists destinations, then a timetable call per route | The version in the URL changes often. Reported as bot-protected. |
| easyJet | No known open endpoint; scraping of the website | No: per route | Open source tooling is scarce, only paid hosted scrapers. Probably needs a headless browser. The hardest. |
| Trenitalia | Unofficial JSON (`lefrecce.it/.../solutions`), reverse-engineered from the site and app | No: per origin–destination pair | Open source clients exist (PHP, Rust, Postman collection). |
| Italo | No known price endpoint; scraping of italotreno.com | No: per pair | The open source `italo-api` crate covers stations and live departures, not prices. |
| FlixBus | Unofficial JSON (`global.api.flixbus.com/search/service/v4/search`, station autocomplete), no key | No: per pair | Returns live prices and seats. Proxies may be needed if requests get blocked. |

Consequences for the design:

- **Destination discovery:** only Ryanair answers "anywhere from X" directly.
  The other operators need a list of the destinations they serve from the
  starting city (a route map, or a curated list of cities per operator), then
  one request per destination and date.
- **Fragility:** every adapter depends on endpoints the operator can change or
  block at any time. Adapters must fail independently: if one breaks, the others
  still return results and the UI says which operator is unavailable.
- **Terms of use:** automated access may conflict with operators' terms. Check
  them before the app goes public (phase 2).

## User input

| Field | Required | Default | Notes |
|---|---|---|---|
| Starting city | Yes | — | City of departure (autocomplete recommended). |
| Departure date | Yes | — | Date of the outbound trip. |
| Return date | Yes | — | Date of the return trip. Must be on or after the departure date. A single date for now, not a range. |
| Outbound departure hour range | No | Any time | e.g. 06:00–12:00. |
| Return departure hour range | No | Any time | e.g. 16:00–22:00. |
| Minimum distance | No | None | Excludes destinations closer than N km to the starting city. |
| Transport types | No | All checked | Checkboxes: ✈️ Plane, 🚆 Train, 🚌 Bus. At least one must be selected. |
| Max results | No | 20 | How many trips to list. A whole number from 1 up to a server-side cap (e.g. 100). |

## Behaviour

1. The user fills in the search form and submits it.
2. From the stored route network, the backend picks the destinations reachable
   directly from the starting city's hubs with the selected transport types,
   and drops those closer than the minimum distance.
3. For those destinations only, the backend asks every provider for:
   - **outbound** direct connections from the starting city on the departure date,
   - **return** direct connections back to the starting city on the return date.
4. Outbound and return connections are matched by destination city into
   **round trips**. A destination with no return connection is discarded.
   The two legs **can use different operators and transport types** (e.g. fly
   out with Ryanair, come back by train with Italo). For each destination, the
   cheapest outbound and the cheapest return that fit the filters are combined.
5. Results are filtered by:
   - selected transport types,
   - outbound and return hour ranges,
   - minimum distance between the starting city and the destination.
6. Results are **sorted by total price (outbound + return), ascending**, in
   **EUR**. The cheapest trip comes first. Only the first **max results**
   trips (default 20) are listed.
7. Each result shows:
   - destination city and distance from the starting city,
   - for each leg: transport type, operator, departure and arrival time,
     duration, price,
   - total price.
8. **Clicking a leg opens the operator's website** in a new tab, on the booking
   page for that connection if possible, or on its homepage otherwise.
   Lazy Traveler does not handle bookings or payments itself.

## Cities, stations and airports

A **city** is the unit the user sees and searches by. Each city groups all its
transport hubs, whatever the type:

- **Milan:** airports MXP (Malpensa), LIN (Linate), BGY (Bergamo); stations
  Milano Centrale, Milano Porta Garibaldi, Milano Rogoredo; FlixBus stops
  Lampugnano and others.
- **Rome:** airports FCO, CIA; stations Roma Termini, Roma Tiburtina; FlixBus
  stops.

The app keeps its own city table, mapping each city to the hub codes every
operator uses (IATA codes for airlines, station IDs for Trenitalia and Italo,
city or stop IDs for FlixBus), plus coordinates for the minimum distance filter.
A search from a city queries all its hubs. Outbound and return legs only need
to match on the **city**: flying into BGY and taking a train back from Milano
Centrale is a valid trip to Milan.

## Route network

Before looking up prices, the app needs to know **which destinations are
reachable directly from each hub**. This is done first, once per hub and
operator, and stored:

- **Airports:** for each airport, the airports each airline flies to directly.
  Ryanair and Wizz Air expose route maps through their endpoints; easyJet shows
  one on its website.
- **Stations and bus stops:** the same idea, the stations or stops reachable
  directly from each hub, per operator.

A price search then only asks about destinations that are known to be
reachable, instead of guessing. The route network is also where the minimum
distance filter is applied, before any price request is sent.

Routes rarely change, so the network is cached for the long term. It is
refreshed periodically (e.g. monthly) to catch new and seasonal routes.

## Caching

Prices change fast, so **cached prices are never shown as the final price**:
the operator's site, opened on click, always has the real one. Caching is still
needed, for different reasons per kind of data:

| Data | Changes | Cache for | Why |
|---|---|---|---|
| City table and hubs | Almost never | Permanently, edited by hand | The app's own reference data. |
| Route network (direct destinations per hub and operator) | Rarely (new and seasonal routes) | Long term, refreshed e.g. monthly | Built once, so price searches only ask about reachable destinations. |
| Prices and schedules | Fast | Minutes (e.g. 10–15 min) | One search fans out to many requests (operators × destinations × 2 dates). Without a short cache, repeated or similar searches would hammer the operators, get the Pi's IP blocked, and be slow on a Raspberry Pi. |

Each result shows when its price was fetched ("price checked 4 min ago").

## Example

> **From:** Milan · **Out:** 2027-02-14, 08:00–14:00 · **Back:** 2027-02-17 ·
> **Min distance:** 300 km · **Transport:** ✈️ 🚆 🚌

| # | Destination | Outbound | Return | Total |
|---|---|---|---|---|
| 1 | Rome | 🚆 Italo 09:10 → 12:20 · €19 | 🚆 Trenitalia 18:05 → 21:15 · €22 | **€41** |
| 2 | Barcelona | ✈️ Ryanair 10:05 → 11:50 · €24 | ✈️ Ryanair 20:30 → 22:10 · €29 | **€53** |
| 3 | Vienna | 🚌 FlixBus 08:30 → 18:15 · €29 | 🚌 FlixBus 07:45 → 17:30 · €31 | **€60** |

Clicking the outbound leg of row 2 opens Ryanair's site for that flight.

## Out of scope (for now)

- Booking, payments, user accounts.
- Trips with changes. Only direct connections are supported.
- Flexible date ranges and one-way trips.
- A destination field.
- Currencies other than EUR.
- Accommodation, car rental.

## Open questions

- **Train and bus routes:** airlines publish route maps, but how is the route
  network built for Trenitalia, Italo and FlixBus (operator endpoints, public
  timetable data such as GTFS, or a hand-curated list)?
- **easyJet and Italo:** is a headless browser acceptable on a Raspberry Pi, or
  should these two start later than the others?
- **Request budget:** how many requests per operator per search are acceptable
  before risking a block?
- **Terms of use:** review each operator's terms before going public.
