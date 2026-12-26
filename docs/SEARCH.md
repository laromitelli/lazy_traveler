# Search and pricing (Phase 5)

Design for P1–P8 in [ANALYSIS.md](ANALYSIS.md). Builds on
[REFERENCE_DATA.md](REFERENCE_DATA.md) (cities, hubs, operator codes) and
[ROUTE_NETWORK.md](ROUTE_NETWORK.md) (who goes where). Request costs come from
the spikes ([spikes/README.md](../spikes/README.md)) and the route figures
measured on 2026-12-25.

Numbers marked *start value* are first guesses to be tuned with the Phase 8
tests and the first weeks on the Pi.

## Provider adapter interface (P1)

One adapter per operator, all with the same shape. The search engine never
calls an operator directly.

```python
class Provider(Protocol):
    name: str                      # "ryanair"
    types: set[str]                # {"plane"}; FlixBus: {"bus", "train"}
    limits: Limits                 # concurrency, rate, timeouts, per-search caps (P4)

    async def routes(self) -> list[Route]:
        """Route network for the refresh job (Phase 4). Not used by searches."""

    def plan(self, trip: TripQuery, destinations: list[Destination]) -> list[Request]:
        """Turn one search into this operator's requests, cheapest first.
        Lets each operator batch its own way: Ryanair asks for all
        destinations of an airport at once, Wizz Air asks for outbound and
        return in one request, easyJet asks per route."""

    async def run(self, request: Request) -> list[Leg]:
        """Send one request (through the price cache, P5) and parse it."""
```

- `TripQuery`: starting city, its codes for this operator, outbound date,
  return date, the two hour ranges.
- `Destination`: city, this operator's codes there, distance, and an
  *indicative price* if the route network has one (FlixBus `min_eur`).
- A request may yield outbound legs, return legs, or both.
- **Errors** (exceptions, one type each, so P6 can react):
  `Blocked` (403, 429, bot challenge), `Timeout`, `Unavailable` (5xx, network),
  `FormatChanged` (the response doesn't parse as expected).
  **No service on that day is not an error**: it is an empty list, and it is
  cached like a price (P5).
- Capabilities are fields, not special cases in the engine:
  `price_kind` (`exact` for one flight/train/ride, `from` for Wizz Air's
  cheapest of the day), `hours_server_side` (Ryanair, Trenitalia start time).

**As built in M3** (`src/lazy_traveler/providers/`):

- `routes()` is not on the adapters: the route refresh (`lazy_traveler.routes`)
  owns the network. Adapters have `plan`, `follow_up` and `run`.
- `follow_up(trip, request, legs)` returns requests that depend on an answer:
  easyJet, FlixBus and Trenitalia ask for the return only when an outbound
  exists; Ryanair asks for returns per country of the destinations it found.
  The engine runs follow-ups as answers arrive and drops repeated keys.
- A `Request` carries its cache `key`, the stops it needs to build legs, and
  the destination's route pairs. Legs also carry `from_code` / `to_code`.
- **Wizz Air** legs: one per departure time in the timetable, all with the
  day's "from" price, and **no arrival time or flight number** (the timetable
  doesn't give them).
- **FlixBus:** one code per destination (the city before an airport stop),
  to keep to 2 requests per destination.
- **Trenitalia:** paging stops when a page has fewer than 10 trains or its
  last train leaves after the hour range ends. HTTP 400 "There are no travel
  solutions" is an empty answer.
- All requests go through `OperatorClient` (`providers/http.py`): semaphore,
  shared 5/s token bucket, one retry after a timeout or 5xx, 403/429 or a
  challenge page → `Blocked` and the breaker (15 min doubling to 2 h), a
  response that doesn't parse → `FormatChanged` and the operator disabled
  until restart. An HTML page where JSON was expected counts as a block.
- `lazy-traveler live-check [operators] [--city milan]` sends 1–6 real
  requests per operator to well-served destinations and prints what came
  back. Never in CI. First run (2026-12-25): all five operators OK.

## Connection model (P2)

```python
@dataclass(frozen=True)
class Leg:
    operator: str            # "easyjet"
    type: str                # plane | train | bus
    direction: str           # out | back
    from_city: str           # city.id
    to_city: str
    from_hub: str            # "Milan Malpensa", "Roma Termini", "Milan Lampugnano"
    to_hub: str
    departure: datetime      # aware, local time zone of the departure hub
    arrival: datetime        # aware, local time zone of the arrival hub
    duration_min: int
    service: str             # flight, train or ride number: "U2 3817", "FR 9519"
    price_eur: Decimal       # per adult, before booking fees
    price_kind: str          # exact | from
    converted: bool          # operator converted from another currency (P8)
    fee_eur: Decimal         # FlixBus: 1.39 per booking; others 0
    booking_url: str | None  # None: Trenitalia (no deep link yet)
    fetched_at: datetime     # when the price was fetched (shown if cached)
```

A **trip** (a result row) is one outbound leg and one return leg between the
same two cities, plus `total_eur`, `distance_km`, `operators` and `types`.
The two legs may use different operators, types and hubs.

Times are stored with their own time zone and shown in local time at each end:
London 07:00 → Milan 10:05 is correct even though the flight takes 2 h 5 min.

## Search algorithm (P3)

1. **Validate** the input (P7).
2. **Starting city** → its codes per operator (`operator_location`), keeping
   only the operators of the selected transport types.
3. **Destinations** → `route WHERE from_city = ?` and `last_seen` within 60
   days, grouped by destination city. One city can be reached by several
   operators and hubs (London: four airports, three airlines, FlixBus).
4. **Distance filter**: drop cities closer than the minimum distance
   (haversine between city centres, R6). Done before any price request.
5. **Plan** the requests per operator, within the budget (P4).
6. **Fetch** prices for all operators in parallel. Results stream to the page
   as they arrive (D6).
7. **Filter legs**:
   - outbound departure inside the outbound hour range, return departure
     inside the return hour range, both in local time at the departure point;
   - Trenitalia trains not `SALEABLE` are dropped;
   - on a same-day return, the return must leave at least **90 minutes**
     after the outbound arrives (*start value*).
   An arrival the next day (night bus, night train) is allowed: only the
   departure time is filtered.
8. **Pair** per destination city: the cheapest outbound and the cheapest
   return, from any operator and hub. Total = outbound + return + fees. A
   FlixBus fee counts once if both legs are FlixBus (one booking), twice
   otherwise. Ties: shorter total travel time first.
9. **Sort** by total, cheapest first, and keep the top *max results*. While
   results stream in, rows are inserted in order and a row is replaced when a
   cheaper pair for that city arrives.
10. **Finish** when every planned request is done or the time limit is hit
    (P4). The page then shows a status line per operator (P6).

One result per destination city. Showing several options per city (a cheaper
bus vs a faster flight) is left for later.

## Request budget (P4)

Most requests come from the operators that price **per route**. Measured for
Milan: 333 airline routes over three airports, 349 FlixBus destinations, 73
train destinations.

| Operator | Requests per search | Cap per search (*start values*) | Parallel | Timeout |
|---|---|---|---|---|
| Ryanair | 1 per home airport (out, all destinations) + 1 per destination country × home airport (back) | none needed (~70 for Milan) | 3 | 15 s |
| Wizz Air | 1 per destination (out and back together) | 80 destinations | 3 | 15 s |
| easyJet | 1 per route out; back only if an outbound exists | 60 routes | 4 | 15 s |
| FlixBus | 2 per destination | 80 destinations | 4 | 15 s |
| Trenitalia | 1–3 pages per direction per destination | 25 destinations, 3 pages per direction | 3 | 20 s |

- **Whole search:** at most **500 requests** and **60 seconds**. After 60 s
  the search stops, keeps what it has, and says so ("Trenitalia: 18 of 25
  destinations checked").
- **Rate per operator:** at most **5 requests a second** across all searches
  running on the server (shared token bucket), so two users searching at once
  don't double the load on one operator.
- **Retries:** one retry after a timeout or 5xx, after 2 s. None after
  403/429 (see P6).
- **Which destinations when there are more than the cap:** after the distance
  filter, by this order:
  1. an indicative price, cheapest first: FlixBus `min_eur` from the route
     network; for easyJet, the Ryanair and Wizz Air prices to the same city
     once they arrive (they are the fastest operators, so they go first);
  2. then distance, farthest first (the point of the app is going somewhere);
  3. Trenitalia: the 25 farthest direct destinations, since nearby ones are
     covered by many trains and are rarely the cheapest *trip*.
- With these caps, Milan stays at about 400 requests, and the slowest
  operator (Trenitalia, 0.9–13 s per request) sets the time.

## Price cache (P5)

A table in SQLite:

```sql
CREATE TABLE price_cache (
  key        TEXT PRIMARY KEY,  -- operator|from|to|date|extra
  fetched_at TEXT NOT NULL,
  legs       TEXT NOT NULL      -- JSON list of Leg, may be empty
);
```

- **Key:** operator, from code, to code (`*` for Ryanair's "all
  destinations"), date. The hour range is **not** in the key: requests ask for
  the whole day and the hours are filtered locally, so one cached day serves
  every hour range. Two exceptions, where the operator applies the hours
  itself: Ryanair (the cheapest fare *in the range* is all it returns) and
  Trenitalia (the start time sets the first page); for them the key includes
  the hour range.
- **Fresh** (under **15 min**): used as is.
- **Stale** (15–60 min): shown at once, marked with its age, and refreshed in
  the background; the row updates if the price changed.
- **Old** (over 60 min): not used; deleted by an hourly clean-up.
- **No service** results (empty lists) are cached for **6 hours**.
- **Identical requests in flight** (two users, same route and day) are sent
  once and shared.

## When an operator fails (P6)

- The search never fails because of one operator. Others' results are shown,
  with a line per operator at the end of the list:
  "Wizz Air is unavailable right now", "Trenitalia: 18 of 25 destinations
  checked (time limit)".
- **Blocked** (403, 429, challenge page): stop sending to that operator for
  **15 minutes**, doubling up to **2 hours** if it happens again (circuit
  breaker, shared by all searches). Logged. Never worked around (no headless
  browser, no proxy rotation).
- **FormatChanged:** the operator is disabled until fixed, and logged loudly;
  this is what will happen when a site changes, and it needs a code change.
- **Timeout / Unavailable** after the retry: that request is skipped; the
  operator is marked "partial".
- Health per operator (last success, last error, breaker state) is kept in
  memory and shown on a status page (Phase 7).

## Input validation (P7)

| Field | Rule |
|---|---|
| Starting city | Must be a starting city (`is_origin`), chosen from the autocomplete. Free text that matches exactly one city name or alias is accepted. |
| Departure date | Today or later (Europe/Rome), at most **365 days** ahead. |
| Return date | On or after the departure date, at most **365 days** ahead. |
| Hour ranges | Whole hours, `from` < `to`, 0–24. Default 0–24. A same-day return also needs the return range to end after the outbound range starts. |
| Minimum distance | 0–3000 km, default 0. |
| Transport types | At least one of plane, train, bus. Default all. |
| Max results | 1–100, default 20. |

Errors are shown next to the field, in English, and the search is not sent.
The same rules run on the server; the page's checks are only for speed.

## Currency (P8)

**All five operators return EUR; no conversion in v1.**

| Operator | How | Checked |
|---|---|---|
| Ryanair | `currency=EUR` | S1, outbound and returns from non-euro countries |
| easyJet | `currency=EUR`; flights from non-euro countries come back **converted** (odd amounts, e.g. BRS→MXP €28.83) | S3 |
| Wizz Air | EUR for routes from Italy, both directions | 2026-12-25: BGY↔BUD (Hungary) and BGY↔TIA (Albania) |
| FlixBus | `currency=EUR` | S6 |
| Trenitalia | always EUR | S4 |

- easyJet legs leaving a non-euro country get `converted = true` and are
  shown as "≈ €28.83": the booking site may charge in pounds.
- **Wizz Air price:** the timetable gives `price` and `originalPrice`
  (e.g. €18.89 and €19.99, BGY→BUD). Until it's checked which one a
  non-member sees on the site, **show the higher** (`originalPrice`), so the
  app never promises a price the user can't get.

## As built in M4 (`src/lazy_traveler/search/`)

- `Searcher` lives as long as the app: the five operator clients (shared
  rate limits and breakers), the in-memory price cache and the limit of 3
  searches at once. `search(input)` yields a `Snapshot` (ranked trips and a
  status per operator) after each answer that changes the list, then a final
  one.
- Destinations per operator come from the route table, farthest first, and
  are cut at the operator's cap (easyJet: its cap counts routes). The
  indicative-price ordering is not used yet: FlixBus `min_eur` isn't stored.
- Requests run in parallel; follow-ups start as answers arrive; repeated keys
  are dropped. Each request costs one unit of the 500 budget (Trenitalia: its
  3 pages). At the time limit the rest is cancelled and the operator line
  says "N of M destinations checked (time limit)".
- Cache: fresh 15 min, stale 15–60 min (shown, refreshed in the same search
  if there is time and budget), "no service" 6 h, at most 50,000 entries.
  Identical requests in flight are sent once, in their own task, so a search
  that gives up doesn't cancel another search's request.
- Same-day returns: a Wizz Air outbound has no arrival time, so it is assumed
  to land 3 hours after departure.
- **5 failures in a row** (timeouts or 5xx) pause an operator for **2
  minutes** (no doubling). Found on the first real runs: Wizz Air answered
  every request with **HTTP 503** when a second Milan search followed the
  first within a minute (about 130 timetable requests), and recovered a minute
  later. The Wizz Air rate and cap are a Phase 8 tuning point.
- `lazy-traveler search --from milan --out ... --back ...` runs one search
  in the terminal. First run (Milan, 10 → 13 Feb 2027, ≥ 300 km): 10 trips in
  29 s with 259 requests (Ryanair 46, easyJet 83, Wizz Air 65, FlixBus 65;
  Trenitalia none yet, as the route probing has not reached Milan).

## Open points

- The *start values* (caps, time limit, cache times, 90 minutes on a same-day
  return) are tuned in Phase 8 and on the Pi.
- More than one result per city (cheapest vs fastest) is not in v1.
- Booking links still to check: Wizz Air and easyJet in a normal browser; no
  Trenitalia deep link yet (show train, time and stations, link to the
  Trenitalia site).


## Which destinations a search asks (changed after M6, 2026-12-26)

- When an operator has more destinations than its cap, a search used to ask
  the **farthest** ones. From Milan, FlixBus asked only 40 of its 320
  destinations, all between Lisbon and about 960 km away, so Zurich (€37
  return), Rome, Venice and Bologna were never asked in an Everywhere search.
- Now the **biggest cities go first**: those that the most direct routes reach, by
  any operator, farther first among equals. Busy routes are where the cheap
  fares are. The minimum distance still filters first.
- The FlixBus cap went from 40 to 80 destinations, since its answers are
  fast. Trenitalia stays at 25, because its requests are slow.
- "Size" counts routes **arriving** at a city, because the route table holds
  routes from the Italian starting cities only. Counting departures would
  make Paris or Zurich look tiny. Preview for Milan by FlixBus: Rome is 1st,
  Venice 3rd, Bologna 6th, Paris 20th, Zurich 33rd, all within the 80.
