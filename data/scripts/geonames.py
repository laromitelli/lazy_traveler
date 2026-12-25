"""GeoNames cities: cities15000 worldwide plus every populated place in Italy (IT.txt)."""
from common import RAW, km, norm

# geonames columns
ID, NAME, ASCII, ALT, LAT, LON, FCLASS, FCODE, CC, POP, TZ = 0, 1, 2, 3, 4, 5, 6, 7, 8, 14, 17


class Cities:
    def __init__(self):
        self.by_id = {}
        self.by_name = {}
        self._load(RAW / "cities15000.txt", lambda f: True)
        # Italy: add smaller comuni (capoluoghi under 15,000 people)
        self._load(RAW / "IT.txt", lambda f: f[FCLASS] == "P" and f[FCODE] in ("PPLA", "PPLA2", "PPLA3", "PPLC"))

    def _load(self, path, keep):
        for line in open(path, encoding="utf-8"):
            f = line.rstrip("\n").split("\t")
            if f[ID] in self.by_id or not keep(f):
                continue
            c = {"geonames_id": int(f[ID]), "name": f[NAME], "ascii": f[ASCII], "country": f[CC],
                 "lat": float(f[LAT]), "lon": float(f[LON]), "pop": int(f[POP] or 0), "tz": f[TZ],
                 "alt": [a for a in f[ALT].split(",") if a]}
            self.by_id[f[ID]] = c
            for n in {norm(x) for x in (f[NAME], f[ASCII], *c["alt"])}:
                if n:
                    self.by_name.setdefault(n, []).append(c)

    def named(self, name, near=None, max_km=None, country=None):
        """Cities called `name`, optionally within max_km of near=(lat, lon); biggest first."""
        out = []
        for c in self.by_name.get(norm(name), []):
            if country and c["country"] != country:
                continue
            if near and max_km is not None and km(near[0], near[1], c["lat"], c["lon"]) > max_km:
                continue
            out.append(c)
        return sorted(out, key=lambda c: -c["pop"])

    def nearest(self, lat, lon, max_km, min_pop=15000, country=None):
        best = None
        for c in self.by_id.values():
            if c["pop"] < min_pop or (country and c["country"] != country):
                continue
            d = km(lat, lon, c["lat"], c["lon"])
            if d <= max_km and (best is None or d < best[0]):
                best = (d, c)
        return best[1] if best else None
