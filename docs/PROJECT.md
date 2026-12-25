# Project setup and quality (Phase 8)

Design for Q1–Q5 in [ANALYSIS.md](ANALYSIS.md). The backlog (Q6) is in
[BACKLOG.md](BACKLOG.md).

## Repository layout (Q1)

```
lazy_traveler/
├── pyproject.toml            # one package, managed with uv (Q2)
├── uv.lock
├── src/lazy_traveler/
│   ├── app.py                # FastAPI app: pages, /cities, /search, /search/stream, /status
│   ├── config.py             # settings from environment variables (Q5)
│   ├── models.py             # TripQuery, Destination, Leg, Trip (P1, P2)
│   ├── db.py                 # SQLite access: reference data and routes (WAL mode)
│   ├── cities.py             # autocomplete over starting cities, in memory (U4)
│   ├── search/
│   │   ├── engine.py         # the algorithm, steps 1–10 (P3)
│   │   ├── budget.py         # caps, deadline, destination ranking (P4)
│   │   ├── cache.py          # in-memory price cache, in-flight sharing (P5, INFRA)
│   │   ├── pairing.py        # cheapest out + back per city, fees, sorting
│   │   └── validation.py     # input rules (P7)
│   ├── providers/
│   │   ├── base.py           # Provider protocol, Request, errors (P1)
│   │   ├── http.py           # shared client: rate limits, timeouts, retries, circuit breaker (P4, P6)
│   │   ├── ryanair.py  easyjet.py  wizzair.py  flixbus.py  trenitalia.py
│   ├── routes/
│   │   └── refresh.py        # route network refresh, Trenitalia nightly batches (N3)
│   ├── refdata/              # the R5 build, moved here from data/scripts
│   ├── cli.py                # `lazy-traveler build-reference | refresh-routes | live-check | backup`
│   └── web/
│       ├── templates/        # Jinja2, from docs/mockup
│       └── static/           # CSS, the range bar script, htmx
├── tests/
│   ├── unit/                 # engine, pairing, budget, cache, validation, time zones
│   ├── providers/            # parsers against saved responses
│   │   └── fixtures/         # from spikes/*/fixtures, plus new ones
│   └── live/                 # real requests, never in CI (Q3)
├── data/
│   ├── curated/              # hand-checked inputs (in git)
│   ├── raw/  build/          # downloads and generated SQLite (not in git)
├── deploy/                   # systemd units and timers, nginx block (INFRA)
├── docs/
└── spikes/                   # Phase 1 history; not imported by the app
```

- One installable package (`src/` layout), so tests import the real code and
  the Pi runs `lazy-traveler` from the venv.
- The reference build lives in `src/lazy_traveler/refdata/` (`lazy-traveler
  build-reference`, M2). `data/scripts/` keeps only the operator fetch
  scripts, which run rarely and only from the Mac.
- `spikes/` stays as it is: the record of what each operator returned.

## Tooling (Q2)

| Need | Choice | Why |
|---|---|---|
| Python | **3.13** | What the Pi has (INFRA). The Mac has 3.9, so uv installs 3.13 locally; nothing changes on the system. |
| Dependencies, venv | **uv** (`uv sync`, `uv.lock`) | One fast tool for the venv, the lock file and the Python version, on the Mac, in CI and on the Pi. |
| Format and lint | **ruff** (`ruff format`, `ruff check`) | One tool, fast; rules: pyflakes, pycodestyle, isort, bugbear, pyupgrade, simplify. |
| Types | **mypy**, strict on `src/` | No Node needed (pyright needs it); the models and adapter interface benefit most. |
| Tests | **pytest**, pytest-asyncio | |

**Runtime dependencies**, kept short: `fastapi`, `uvicorn`, `jinja2`,
`httpx` (async HTTP with connection pooling), `pydantic-settings`. HTMX is a
single static file served by the app, not a dependency.

`httpx` uses the same TLS stack as the `urllib` the spikes used, which every
operator accepted (Wizz Air rejects only curl's fingerprint, INFRA). The first
live check confirms it per operator before an adapter is called done.

## Test strategy (Q3)

1. **Unit tests** (most of the tests), no network:
   - search engine with fake providers: pairing across operators and hubs,
     fees counted once or twice, ties, max results, streaming order;
   - hour filters in local time, next-day arrivals, the 90-minute rule on a
     same-day return, time zones (London → Milan);
   - budget: caps, ranking, deadline stops the search and reports "18 of 25";
   - cache: fresh, stale with background refresh, expiry, empty results,
     shared in-flight requests;
   - validation (P7), one test per rule;
   - autocomplete ranking (Mailand → Milan, `forli` → Forlì).
2. **Adapter tests** against **saved responses** (the 52 spike fixtures, plus
   new ones as needed): each adapter parses them into the expected `Leg`s,
   and maps bad input to the right error (`FormatChanged` on a changed
   shape, `Blocked` on 403/429). A fake transport replays the files, so CI
   never calls an operator.
3. **Live check** (`lazy-traveler live-check`): one small real search per
   operator (Milan, a date about six weeks ahead), checking that the
   response still parses and saving it as a new fixture when asked. Run by
   hand before a release and **weekly on the Pi** by a systemd timer. Not on
   GitHub: CI runs on datacenter IPs that operators block more often, and the
   repo is public.
4. **Reference data checks**: the R5 build's report must have no new
   unexpected entries; a test reads `data/curated/` and checks its format.

Coverage is not a target in itself; every bug found later gets a test.

## CI (Q4)

GitHub Actions, on every push and pull request:

```yaml
- uses: astral-sh/setup-uv
- run: uv sync --locked
- run: uv run ruff format --check
- run: uv run ruff check
- run: uv run mypy src
- run: uv run pytest tests/unit tests/providers
```

One job, Ubuntu, Python 3.13 (uv-managed). No Docker image (D7), no
deployment from CI: the Pi is updated by hand (`git pull`, `uv sync`,
restart the service) until that becomes tedious.

## Configuration (Q5)

Settings come from environment variables with the prefix `LT_`, read by
`pydantic-settings`. On the Pi they live in `/home/luca/lazy_traveler/.env`,
not in git. Defaults are the *start values* from [SEARCH.md](SEARCH.md):

| Variable | Default | Meaning |
|---|---|---|
| `LT_DB_PATH` | `data/build/reference.sqlite` | Reference data and routes |
| `LT_OPERATORS` | `ryanair,easyjet,wizzair,flixbus,trenitalia` | Enabled operators |
| `LT_MAX_RESULTS_CAP` | `100` | Upper limit for "Results" |
| `LT_SEARCH_MAX_REQUESTS` | `500` | Per search |
| `LT_SEARCH_DEADLINE_S` | `60` | Per search |
| `LT_MAX_CONCURRENT_SEARCHES` | `3` | Queue beyond this |
| `LT_RATE_PER_OPERATOR` | `5` | Requests per second, all searches together |
| `LT_CAP_<OPERATOR>` | wizzair 80, easyjet 60, flixbus 40, trenitalia 25 | Destinations per search |
| `LT_CACHE_FRESH_S` / `LT_CACHE_STALE_S` / `LT_CACHE_EMPTY_S` | 900 / 3600 / 21600 | Price cache times |
| `LT_SAME_DAY_GAP_MIN` | `90` | Minimum gap on a same-day return |
| `LT_ROUTE_MAX_AGE_DAYS` | `60` | Skip routes not seen since |
| `LT_LOG_LEVEL` | `INFO` | |

Per-operator timeouts, concurrency and page limits stay in each adapter's
`Limits` (code, not configuration): they describe the operator, not the
deployment.
