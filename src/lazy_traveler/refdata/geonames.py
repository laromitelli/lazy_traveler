"""GeoNames cities: cities15000 worldwide plus every populated place in Italy (IT.txt)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from lazy_traveler.geo import km, norm

ID, NAME, ASCII, ALT, LAT, LON, FCLASS, FCODE, CC, POP, TZ = 0, 1, 2, 3, 4, 5, 6, 7, 8, 14, 17
ITALIAN_ADMIN_SEATS = ("PPLA", "PPLA2", "PPLA3", "PPLC")


@dataclass(frozen=True, eq=False)
class GeoCity:
    geonames_id: int
    name: str
    ascii: str
    country: str
    lat: float
    lon: float
    pop: int
    tz: str
    alt: tuple[str, ...] = field(default=())


class Cities:
    def __init__(self, raw: Path) -> None:
        self.by_id: dict[int, GeoCity] = {}
        self.by_name: dict[str, list[GeoCity]] = {}
        self._load(raw / "cities15000.txt", lambda f: True)
        # Italy: add smaller comuni (capoluoghi under 15,000 people)
        self._load(raw / "IT.txt", lambda f: f[FCLASS] == "P" and f[FCODE] in ITALIAN_ADMIN_SEATS)

    def _load(self, path: Path, keep: Callable[[list[str]], bool]) -> None:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                f = line.rstrip("\n").split("\t")
                gid = int(f[ID])
                if gid in self.by_id or not keep(f):
                    continue
                c = GeoCity(
                    gid,
                    f[NAME],
                    f[ASCII],
                    f[CC],
                    float(f[LAT]),
                    float(f[LON]),
                    int(f[POP] or 0),
                    f[TZ],
                    tuple(a for a in f[ALT].split(",") if a),
                )
                self.by_id[gid] = c
                for n in {norm(x) for x in (c.name, c.ascii, *c.alt)}:
                    if n:
                        self.by_name.setdefault(n, []).append(c)

    def named(
        self,
        name: str,
        near: tuple[float, float] | None = None,
        max_km: float | None = None,
        country: str | None = None,
    ) -> list[GeoCity]:
        """Cities called `name`, optionally within max_km of near=(lat, lon); biggest first."""
        out = []
        for c in self.by_name.get(norm(name), []):
            if country and c.country != country:
                continue
            if near and max_km is not None and km(near[0], near[1], c.lat, c.lon) > max_km:
                continue
            out.append(c)
        return sorted(out, key=lambda c: -c.pop)

    def nearest(
        self, lat: float, lon: float, max_km: float, min_pop: int = 15000, country: str | None = None
    ) -> GeoCity | None:
        best: tuple[float, GeoCity] | None = None
        for c in self.by_id.values():
            if c.pop < min_pop or (country and c.country != country):
                continue
            d = km(lat, lon, c.lat, c.lon)
            if d <= max_km and (best is None or d < best[0]):
                best = (d, c)
        return best[1] if best else None
