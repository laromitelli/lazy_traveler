# Lazy Traveler — Reference data design

Phase 3 of [ANALYSIS.md](ANALYSIS.md) (R1–R4, R6). The spikes
([spikes/README.md](../spikes/README.md)) showed that our own city table is the
core of the app: every operator names places differently, and the search,
the pairing of outbound and return legs, and the distance filter all work on
**our** cities.

## Principles

1. **The city is what the user sees.** Searches start from a city, results are
   grouped by destination city, and the minimum distance is measured between
   cities.
2. **Operators never decide what a city is.** Ryanair puts BGY in "Bergamo",
   Wizz Air groups BGY and MXP as "MIL", FlixBus has its own city UUIDs,
   Trenitalia has "Tutte le stazioni" ids. All of these are mapped to our cities.
3. **Operator codes are stored, not looked up at search time.** Lookups by name
   picked wrong places in the spikes (Verona → airport, La Spezia → bus stop).
   Codes are resolved once, reviewed, and saved.
4. **Generated, then reviewed.** Most of the table is built by a script from
   open data and operator lists. A small overrides file holds every manual
   decision, so a rebuild never loses them.

## Schema (SQLite, D3)

Four tables.

### `city` (R1)

| Column | Type | Example | Notes |
|---|---|---|---|
| `id` | text, PK | `milan` | Stable slug, English. |
| `name_en` | text | `Milan` | Shown in the UI (D10: English). |
| `name_local` | text | `Milano` | |
| `aliases` | JSON list | `["Milano", "Mailand", "MIL"]` | Matched by the autocomplete (U4). |
| `country` | text | `IT` | ISO 3166-1 alpha-2. |
| `lat`, `lon` | real | `45.4642`, `9.1900` | City centre. Used for the distance filter (R6). |
| `timezone` | text | `Europe/Rome` | IANA name. Operators give local times; overnight trips need it. |
| `is_origin` | bool | `true` | Can be chosen as a starting city. False for destination-only cities. |
| `source` | text | `geonames:3173435` | Where the row came from. |

### `hub`

A physical place where a trip starts or ends: airport, train station, bus
stop.

| Column | Type | Example | Notes |
|---|---|---|---|
| `id` | text, PK | `apt:BGY`, `stn:milano-centrale` | Prefix by type. |
| `type` | text | `airport` / `station` / `bus_stop` | |
| `name` | text | `Milan Bergamo` | Shown on each leg in the results. |
| `lat`, `lon` | real | | |
| `iata` | text | `BGY` | Airports only. |

### `hub_city`

Which cities a hub serves. Usually one; sometimes two.

| Column | Type | Example | Notes |
|---|---|---|---|
| `hub_id` | text | `apt:BGY` | |
| `city_id` | text | `milan` | |
| `role` | text | `primary` / `also` | BGY: `milan` primary, `bergamo` also. |
| `km` | real | `46` | Hub to city centre, computed. |

A search from Bergamo uses BGY too; a result landing at BGY is shown as
"Milan" with the airport name on the leg.

### `operator_location` (R2)

The code each operator uses, and what it maps to. This is the only table the
operator adapters read.

| Column | Type | Example | Notes |
|---|---|---|---|
| `operator` | text | `trenitalia` | `ryanair`, `easyjet`, `wizzair`, `trenitalia`, `flixbus` (`italo` later). |
| `code` | text | `830001650` | The operator's own id. |
| `level` | text | `city` / `hub` | Trenitalia "Tutte le stazioni" and FlixBus UUIDs are city-level; IATA codes are hub-level. |
| `city_id` | text | `milan` | Always set. |
| `hub_id` | text, nullable | `apt:BGY` | Set when `level = hub`. |
| `operator_name` | text | `Milano ( Tutte Le Stazioni )` | As the operator spells it, for review. |
| `verified` | bool | `true` | Checked by hand or by a successful search. |

Milan, as found in the spikes:

| operator | code | level | hub |
|---|---|---|---|
| ryanair | `BGY`, `MXP` | hub | `apt:BGY`, `apt:MXP` |
| easyjet | `MXP`, `LIN` | hub | `apt:MXP`, `apt:LIN` |
| wizzair | `BGY`, `MXP` | hub | `apt:BGY`, `apt:MXP` |
| flixbus | `40ddcc6e-8646-11e6-9066-549f350fcb0c` | city | — (covers Lampugnano, San Donato, Assago, ...) |
| trenitalia | `830001650` | city | — (covers Centrale, Porta Garibaldi, Rogoredo, ...) |

A city without a "Tutte le stazioni" id would instead have one `hub`-level
Trenitalia row per station.

## Sources (R3)

| Data | Source | Why | Licence |
|---|---|---|---|
| Cities: names, alternate names, coordinates, time zone, country | **GeoNames** `cities15000` + `alternateNames` | One open source with everything the `city` table needs. | CC BY 4.0: needs attribution in the app. |
| Airports: name, IATA, coordinates, municipality | **OurAirports** `airports.csv` | Complete, open, updated often. Cross-checked with the operators' own airport lists (Ryanair active airports, Wizz Air map, easyJet route map), which also tell us which airports matter. | Public domain. |
| Airport ↔ city marketing | Operators' airport names ("Milan Bergamo", "Paris Beauvais", "Stockholm Skavsta") | Tells which city an airport is sold as. Input to the R4 rule. | — |
| FlixBus cities | FlixBus `autocomplete` and `reachable` (S6) | Gives the city UUID with coordinates; matched to our city by name + distance. | — |
| Trenitalia ids | **By hand**, helped by `locations/search` (S4) | Prefer the "Tutte le stazioni" id, which covers every station of the city. Where there is none, store **every relevant station** of the city, not just the main one (see "Cities with several stations"). Every id verified with a probe search. | — |
| Stations (as hubs) | From Trenitalia and FlixBus search results | Only needed to show the station name on a leg; stored as they are seen. | — |

Licences still to be confirmed against each source's current terms (L1/L4).

## Assigning hubs to cities (R4)

**Rule:** an airport's primary city is the city the operators sell it as,
if the airport is **at most 75 km** from that city's centre (limit confirmed
2026-12-25). "Sold as" is the **first city named** in the operator's airport
name, trying Ryanair, then Wizz Air, then easyJet ("Venice Treviso" → Venice,
"Bologna Forlì-Ravenna" → Bologna, "Salerno (Naples)" → Salerno). Otherwise it
belongs to the city it sits in (within 20 km). The city it physically sits in
gets an `also` link. If there is no GeoNames city within 20 km (small islands,
resorts: Mykonos, Figari, Hahn), the airport becomes its own city, named after
the operator's airport name without the far-away city ("Frankfurt Hahn" →
Hahn).

Distances measured from the spike data:

| Airport | Sold as | km to centre | Result |
|---|---|---|---|
| LIN, MXP, BGY | Milan | 7, 42, 46 | Milan. BGY also Bergamo. |
| VCE, TSF | Venice | 7, 26 | Venice. TSF also Treviso. |
| FCO, CIA | Rome | 23, 14 | Rome. |
| CDG, ORY, BVA | Paris | 22, 14, 69 | Paris (BVA is close to the limit). BVA also Beauvais. |
| LGW, LTN, STN, SEN | London | 39, 45, 50, 57 | London. |
| CRL | Brussels | 44 | Brussels. CRL also Charleroi. |
| WMI | Warsaw | 35 | Warsaw. |
| ARN | Stockholm | 37 | Stockholm. |
| NYO Skavsta | Stockholm | 89 | **Nyköping**, not Stockholm. |
| HHN Hahn | Frankfurt | 103 | **Hahn**, not Frankfurt. |
| GRO, REU | Girona, Reus | 76, 88 to Barcelona | Their own cities, not Barcelona. |
| PSA | Pisa | 69 to Florence | Pisa (not sold as Florence). |

### Cities with several stations

Like airports, a city can have **more than one train station** (Milano
Centrale, Porta Garibaldi, Rogoredo; Roma Termini, Tiburtina; Napoli Centrale,
Afragola) and more than one bus stop. The design treats them the same way:

- Each station is a `hub` of type `station`, linked to its city in `hub_city`
  (same 75 km rule for outlying ones, e.g. a high-speed station outside the
  city).
- **Trenitalia:** when a "Tutte le stazioni" id exists, it is stored as one
  `city`-level row and covers all the stations in one search. When it does
  not, each station gets its own `hub`-level row in `operator_location`, and
  the adapter searches from **each** of them and keeps the cheapest.
- **FlixBus:** the city UUID already covers all its stops (Milan: Lampugnano,
  San Donato, Assago, ...). Stops are stored as hubs only to show their name
  on a leg.
- Outbound and return can use **different stations of the same city**
  (out from Milano Centrale, back to Porta Garibaldi), exactly as with
  airports, because legs are paired by city.

Only ambiguous names need a manual decision (e.g. "Nizza" is not Nice).

Every exception and every hand-picked code lives in reviewed files in
`data/curated/`, applied after the generated data (built in R5; CSV rather
than YAML, so the build needs only the standard library):

- `trenitalia.csv`: every Trenitalia id per capoluogo, with `verified` 1/0 and
  a note (e.g. "another town with a similar name", "minor station").
- `hub_city_overrides.csv`: `hub_id,geonames_id,role,note`, to force a hub's
  city. Empty in the first build: the rule above needed no exceptions.

**Trenitalia ids, as built:** 27 starting cities have a "Tutte le stazioni" id.
The others use their main station, plus a second one only when it is on a
different line (Como Lago, Varese Nord, Novara Nord, Caltanissetta Xirbi,
Pescara Porta Nuova, Potenza Superiore, Prato Porta al Serraglio). Minor halts
are kept in the file with `verified=0`: each extra station adds a full set of
searches, and Trenitalia is already the slowest operator (S4). An id counts as
verified only if a probe search finds a **train**: FrecciaLink or replacement
buses do not count, since v1 has direct trips only.

## Distance (R6)

The minimum distance filter uses the **straight-line (haversine) distance
between city centres**: starting city and destination city, from `city.lat` /
`city.lon`. Not hub to hub, so that Milan → London is the same distance
whichever airports are used. The result list shows this distance.

## Scope of the first build (D9, R5)

- **Starting cities** (`is_origin = true`): the Italian **comuni capoluogo**
  (provincial capitals, 119 per the decision of 2026-12-25), **only those
  served by Trenitalia**. Source: the official ISTAT list of comuni capoluogo;
  the build checks the count against it. A capoluogo with no Trenitalia station
  (e.g. one served only by regional or private railways) is not a starting
  city in v1, but can still be a destination. Each starting city gets a
  hand-picked, verified Trenitalia id; its airports and FlixBus city come from
  the generated data.
- **Destinations:** every city reached directly from those starting cities in
  the route network. Expected to be mostly Europe, plus North Africa and the
  Middle East (e.g. Marrakech, Sharm El Sheikh from the spikes).

Build steps (R5, built: see [data/README.md](../data/README.md) and the
review report [data/REVIEW.md](../data/REVIEW.md)):

1. Load GeoNames cities for the countries the five operators serve.
2. Load airports (OurAirports), keep those in any operator's list, assign them
   with the R4 rule.
3. Load FlixBus city ids for each starting city (autocomplete, nearest within
   25 km). FlixBus and Trenitalia **destination** codes come with the route
   network (Phase 4), since they depend on what is reachable.
4. Add Trenitalia ids by hand for the starting cities (the capoluoghi),
   verify each with a probe search. Capoluoghi where
   no Trenitalia id works are listed in the review report and set
   `is_origin = false`.
5. Apply `data/curated/hub_city_overrides.csv`.
6. Write the SQLite file and a **review report**: unmatched codes, cities
   matched by distance only, hubs near the 75 km limit.
7. Check the main cities by hand (Milan, Rome, Venice, Naples, Turin, Bologna,
   Florence, Bari, Palermo, Catania, plus London, Paris, Barcelona).

## Decisions

- **Airport-to-city limit:** 75 km (2026-12-25).
- **Starting cities in v1:** the comuni capoluogo served by Trenitalia
  (2026-12-25).
- **Several stations per city:** a city can have several train stations and
  bus stops, like several airports; all of them are searched and legs are
  paired by city (2026-12-25).

## First build results (R5, 2026-12-25)

- 119 capoluoghi; **105 starting cities**. 14 are not: 6 Sardinian ones have no
  Trenitalia station; Aosta, Avellino, Campobasso, Carbonia, Iglesias, Fermo,
  Matera and Urbino are reached by Trenitalia only with a bus first leg.
- 438 cities, 325 airports, 85 stations; codes: Ryanair 224, Wizz Air 192,
  easyJet 167, Trenitalia 112, FlixBus 95.
- Florence has no airport: no v1 operator flies to FLR, and Pisa (69 km) is
  sold as Pisa.
- 24 capoluoghi are not on FlixBus (most of Sardinia, Pavia, Latina, Lecco, ...).
- Station hubs have no coordinates yet (the Trenitalia lookup returns none);
  not needed, since distance is between city centres.
- Non-Italian cities have their English name as `name_local`; their local
  names are in `aliases` (München, Wien), which is what the autocomplete needs.
