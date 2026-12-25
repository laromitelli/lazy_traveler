# Route network (Phase 4)

Design for N1–N4 in [ANALYSIS.md](ANALYSIS.md). The route network answers one
question before any price is fetched: **from this starting city, which
destination cities can each operator reach with a direct connection?** It is
cached long term and refreshed monthly; prices are never part of it.

Builds on [REFERENCE_DATA.md](REFERENCE_DATA.md): routes are stored between
**operator codes** (an IATA code, a FlixBus city id, a Trenitalia id), each
already linked to one of our cities.

All figures below were measured on 2026-12-25 with a Phase 4 script (now
replaced by `lazy-traveler refresh-routes`, `src/lazy_traveler/routes/`),
from this Mac.

## Schema (N1)

```sql
CREATE TABLE route (
  operator      TEXT NOT NULL,   -- ryanair | wizzair | easyjet | flixbus | trenitalia
  from_code     TEXT NOT NULL,   -- operator_location.code
  to_code       TEXT NOT NULL,
  from_city     TEXT NOT NULL REFERENCES city(id),
  to_city       TEXT NOT NULL REFERENCES city(id),
  type          TEXT NOT NULL,   -- plane | train | bus
  seasonal      INTEGER NOT NULL DEFAULT 0,
  first_seen    TEXT NOT NULL,   -- date of the refresh that first found it
  last_seen     TEXT NOT NULL,   -- date of the last refresh that found it
  PRIMARY KEY (operator, from_code, to_code)
);
CREATE INDEX route_from_city ON route (from_city);
CREATE TABLE route_refresh (     -- one row per operator per refresh run
  operator TEXT, started TEXT, finished TEXT, status TEXT,   -- ok | partial | failed
  requests INTEGER, routes_found INTEGER, note TEXT
);
```

- Codes, not hubs: FlixBus and Trenitalia "Tutte le stazioni" ids are
  city-level, so a hub-to-hub table could not hold them. The hub, where there
  is one, comes from `operator_location`.
- A search reads `route WHERE from_city = ?` (outbound) and assumes the return
  uses the same route reversed. The return price search confirms it: if no
  return exists, that destination just has no result.
- `type` comes from the operator, except FlixBus: a FlixTrain-only route is
  `train` (decision from S6). The `reachable` data only gives categories per
  destination, so a destination served by both bus and FlixTrain is stored as
  `bus` and the price search sets the real type per ride.

## How routes are discovered (N2)

| Operator | Source | Requests per refresh | Time | Result |
|---|---|---|---|---|
| Ryanair | `routes/en/airport/{IATA}`, once per Italian airport | 32 | 8 s for the three airlines | 1001 routes, 156 destinations |
| Wizz Air | `asset/map`, one call for the whole network, `isDirectFlight` only | 2 (version + map) | (included) | 453 routes from 30 Italian airports, 115 destinations |
| easyJet | `routemap` page, `dests` per airport | 1 | (included) | 285 routes from 19 Italian airports, 94 destinations |
| FlixBus | `cities/{id}/reachable?limit=5000`, `interconnection: false` only | 90 (one per starting city on FlixBus) | 33 s | 5484 direct routes, 618 destinations (399 in Italy) |
| Trenitalia | **probe search** between every pair of starting cities, `noChanges`, direct = one node that is a train | ≈ 5,800 (estimated) | ≈ 85 min (estimated) | sample: 174 of 309 pairs direct (56 %) |

**Airlines:** all three publish their network; nothing to compare. One detail:
Wizz Air sometimes lists a destination as a metropolitan area code (`MIL`,
`LON`, `PAR`, `ROM`, `VEN`, `WSW`, `OOS`) instead of an airport. The build
expands it to the airports with that `mac` in the same map. `ALY` (Alexandria)
is not in OurAirports and is dropped (outside the scope anyway).

**FlixBus:** `reachable` vs the official GTFS feed (S6): `reachable` is one
request per city, already says "direct", and gives coordinates and a min
price. GTFS is 35 MB a week and needs a timetable analysis to find direct
pairs. **Use `reachable`; keep GTFS as the fallback** if the endpoint goes.
Destinations are new cities for us (618): matched to GeoNames by name within
25 km, otherwise made a city of their own, as for airports. A stop named as
an airport ("Milan Malpensa Airport") within 5 km of one of our airports
belongs to that airport's city (R4). First real run (M2): 5,599 routes, 426
new cities (332 from GeoNames, 94 made from the stop).

**Trenitalia:** there is no route endpoint and no national open timetable:
the only official Trenitalia GTFS on the
[Mobility Database](https://mobilitydatabase.org/feeds/gtfs/mdb-1052) covers
Sardinia (31 stops), and Transitland's entries are regional. A curated list
would go stale and miss regional trains. So: **probe each pair** of starting
cities once per refresh, on a Wednesday about six weeks ahead, and keep the
pair if any direct train appears. Only one direction is probed (A→B); B→A is
assumed. Measured on Milan, Rome and Ancona: 330 requests for 309 pairs,
0.9 s each with 3 workers. For all 105 starting cities: 5,460 pairs, so about
5,800 requests. Cities searched from two stations (Como, Varese, ...) count
each station pair.

The sample looks right: Milan reaches 73 starting cities directly, including
the night Intercity to Palermo, Catania, Messina and Siracusa; Ancona reaches
34.

**Trenitalia destinations beyond the starting cities** (Paris, Zurich,
Munich, Vienna, the Italian resorts) are not probed in v1. Adding one costs
105 probes per refresh; a short curated list can come later.

## Refresh job (N3)

- **When:** monthly, at night. Airlines and FlixBus run in one go (about
  2 minutes). Trenitalia runs **spread over the month**: about 200 pairs a
  night, so a full pass takes about 28 nights and no night sends more than
  about 220 requests. This keeps the load per night well below a single busy
  search day.
- **New route:** inserted with `first_seen = last_seen = today`.
- **Route seen again:** `last_seen = today`.
- **Route not seen:** kept. A search skips routes whose `last_seen` is older
  than **60 days** (two missed refreshes); rows older than **180 days** are
  deleted. Seasonal routes stay because the operators keep listing them out of
  season.
- **Failed refresh:** a run is `failed` if requests fail, and `partial` if it
  finds fewer than **70 %** of the routes the operator had before (a format
  change or a block looks like this). In both cases nothing is written for
  that operator: the old routes stay, and the run is recorded in
  `route_refresh` with the reason. Phase 7 (O-tasks) decides how this is
  shown (log line, status page).
- **Trenitalia batches** (M2): a pair whose requests fail is left unprobed and
  comes first in the next batch; the batch is `failed` (nothing written) only
  if more than 20 % of its pairs fail, and `partial` if fewer than 70 % of the
  pairs that had a direct train before still have one (when at least 10 did).
  Trenitalia answers **HTTP 400 "There are no travel solutions"** when a pair
  has no direct train: that is a normal "no", not a failure. Progress is kept
  in `trenitalia_probe (city_a, city_b, last_probed, direct)`.
- **New starting city or new code:** the refresh picks it up automatically,
  because it reads the codes from `operator_location`.

## Size (N4)

| | Rows |
|---|---|
| Airline routes from Italy | ≈ 1,740 |
| FlixBus direct routes | ≈ 5,480 |
| Trenitalia direct pairs (both directions stored) | ≈ 6,100 (56 % of 5,460, × 2) |
| **Total** | **≈ 13,300** |

At well under 200 bytes a row this is under 3 MB, next to a 0.3 MB city
table: no concern for SQLite on the Pi. A search reads at most a few hundred
rows (Milan: about 760 routes over all operators) through the
`from_city` index.

## What this means for a search (input to Phase 5)

Destinations per starting city are many: Milan has 333 airline routes over
three airports (176 different airports), 349 FlixBus destinations and 73
train destinations. The request budget (P4) has to pick from these, using the
minimum distance filter first and then FlixBus popularity, the "min price"
from `reachable` and the airlines' "anywhere" fares (Ryanair) to rank them.


## Trenitalia probing order (added after M6, 2026-12-25)

- On the Pi, the first searches from Milan showed no trains. The Pi's
  database was built fresh, so it had no Trenitalia routes yet, and at 200
  pairs a night in alphabetical order Milan–Bologna could have taken weeks.
- Now never-probed pairs go first, then the least recently probed. Within
  that, pairs of two big cities come first. "Big" means many direct routes by
  any operator, and the smaller city of the pair decides.
- The nightly job runs `--pairs 200 --first-pass 2800`. While some pair has
  never been probed, a batch takes 2,800 pairs. That's about 3,200 requests
  at about 1–2 a second, so roughly 35 minutes a night and the whole network
  in two nights. After that, 200 a night.
- `refresh-routes trenitalia --city milan` probes one city's pairs, about
  110 requests for Milan.
