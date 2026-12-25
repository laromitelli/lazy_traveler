# Lazy Traveler

A search engine for cheap trips: give a starting city in Italy and two dates,
and it lists the cheapest **direct round trips** to anywhere, by plane, train
and bus (Ryanair, easyJet, Wizz Air, Trenitalia, FlixBus), cheapest first.

Work in progress. Design: [docs/SCENARIO.md](docs/SCENARIO.md) and
[docs/ANALYSIS.md](docs/ANALYSIS.md); plan: [docs/BACKLOG.md](docs/BACKLOG.md).

## Development

Needs [uv](https://docs.astral.sh/uv/); it installs Python 3.13 by itself.

```bash
uv sync                                  # create .venv with all dependencies
uv run lazy-traveler serve               # http://localhost:8090
uv run pytest                            # tests (no network)
uv run ruff format && uv run ruff check  # format and lint
uv run mypy                              # type check
```

Data (see [data/README.md](data/README.md)):

```bash
uv run lazy-traveler build-reference     # reference data -> data/build/lazy_traveler.sqlite
uv run lazy-traveler refresh-routes      # route network (real requests to the operators)
uv run lazy-traveler live-check          # a few real requests per operator: do the adapters still work?
```

Settings come from environment variables starting with `LT_` (or a `.env`
file); see [docs/PROJECT.md](docs/PROJECT.md#configuration-q5).

## Data credits

City data © [GeoNames](https://www.geonames.org/) (CC BY 4.0) and
[ISTAT](https://www.istat.it/) (CC BY 4.0); airports from
[OurAirports](https://ourairports.com/) (public domain).
