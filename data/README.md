# Reference data (R5)

Builds the city / hub / operator-code tables designed in
[docs/REFERENCE_DATA.md](../docs/REFERENCE_DATA.md) into
`data/build/reference.sqlite`, plus a review report, [REVIEW.md](REVIEW.md).

Scripts use the Python standard library only (3.9+).

## Folders

| Folder | In git | What |
|---|---|---|
| `raw/` | no | Downloaded open data and operator lists. Re-downloadable. |
| `curated/` | **yes** | Hand-reviewed inputs: Trenitalia ids, hub → city overrides. Never overwritten by scripts. |
| `build/` | no | Generated SQLite. |
| `scripts/` | yes | The build. |

## Sources and licences

| File in `raw/` | Source | Licence |
|---|---|---|
| `istat_comuni.xlsx` | [ISTAT, Elenco comuni italiani](https://www.istat.it/it/archivio/6789) | CC BY 4.0 — credit ISTAT |
| `cities15000.txt`, `IT.txt` | [GeoNames](https://download.geonames.org/export/dump/) | CC BY 4.0 — credit GeoNames |
| `airports.csv` | [OurAirports](https://ourairports.com/data/) | Public domain |
| `operators/*.json` | Operator websites (see `fetch_operators.py`) | Operator terms (L1) |

The app must show the ISTAT and GeoNames credits (e.g. in an About page).

## Rebuild

```bash
cd data/raw
curl -fLO https://www.istat.it/storage/codici-unita-amministrative/Elenco-comuni-italiani.xlsx && mv Elenco-comuni-italiani.xlsx istat_comuni.xlsx
curl -fLO https://download.geonames.org/export/dump/cities15000.zip && unzip -o cities15000.zip
curl -fLO https://download.geonames.org/export/dump/IT.zip && unzip -o IT.zip IT.txt
curl -fLO https://davidmegginson.github.io/ourairports-data/airports.csv
cd ../..
uv run data/scripts/fetch_operators.py     # airports, FlixBus ids, Trenitalia candidates (~5 min)
uv run data/scripts/propose_trenitalia.py  # only prints a diff if curated/trenitalia.csv exists
uv run lazy-traveler build-reference       # writes build/lazy_traveler.sqlite and REVIEW.md
uv run lazy-traveler refresh-routes        # airline and FlixBus routes (~130 requests)
uv run lazy-traveler refresh-routes trenitalia --pairs 200   # one nightly Trenitalia batch
```

`build-reference` replaces the reference tables only: the route tables, and
the cities and FlixBus codes the route refresh added, are kept. It also stores
a copy of the GeoNames cities (`place`), so the route refresh can match new
FlixBus destinations on the Pi without `raw/`.

## Starting cities

The 119 ISTAT *comuni capoluogo* (flag "capoluogo di provincia / città
metropolitana / libero consorzio", 2026 list including the new Sardinian
provinces). A capoluogo is a starting city only if it has at least one
Trenitalia id whose probe search returns a train (not only FrecciaLink buses).

## Editing by hand

- `curated/trenitalia.csv`: one row per Trenitalia id. Set `verified` to 1/0,
  add rows for extra stations of a city, write the reason in `note`.
  `level=city` is a "Tutte le stazioni" id; `level=hub` is a single station.
- `curated/hub_city_overrides.csv`: `hub_id,geonames_id,role,note` to force an
  airport's primary city (or add an "also" link).
- `curated/flixbus_overrides.csv`: `istat,code,name,note` to replace the
  FlixBus id found for a capoluogo (Brescia: the city, not the train station
  stop).
