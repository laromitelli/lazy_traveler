"""Starting cities: the ISTAT comuni capoluogo, matched to GeoNames."""
import istat
from common import RAW


def capoluoghi(cities):
    """[{istat, name_local, region, unit, city}] where city is the GeoNames row (or None)."""
    out = []
    for c in istat.capoluoghi(RAW / "istat_comuni.xlsx"):
        local = c["name"].split("/")[0].strip()  # "Bolzano/Bozen" -> "Bolzano"
        match = cities.named(local, country="IT") or cities.named(c["name"], country="IT")
        out.append({"istat": c["istat"], "name_local": local, "name_full": c["name"],
                    "region": c["region"], "unit": c["unit"], "city": match[0] if match else None})
    return out
