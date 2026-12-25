"""Starting cities: the ISTAT comuni capoluogo, matched to GeoNames."""

from dataclasses import dataclass
from pathlib import Path

from lazy_traveler.refdata import istat
from lazy_traveler.refdata.geonames import Cities, GeoCity


@dataclass(frozen=True)
class Capoluogo:
    istat: str
    name_local: str  # "Bolzano"
    name_full: str  # "Bolzano/Bozen"
    region: str
    unit: str
    city: GeoCity | None


def capoluoghi(cities: Cities, raw: Path) -> list[Capoluogo]:
    out = []
    for c in istat.capoluoghi(raw / "istat_comuni.xlsx"):
        local = c["name"].split("/")[0].strip()
        match = cities.named(local, country="IT") or cities.named(c["name"], country="IT")
        out.append(
            Capoluogo(c["istat"], local, c["name"], c["region"], c["unit"], match[0] if match else None)
        )
    return out
