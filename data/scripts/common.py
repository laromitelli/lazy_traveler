"""Shared helpers for the operator fetch scripts. Geography and matching live in lazy_traveler.geo
and lazy_traveler.refdata; run these scripts with `uv run` so the package is importable."""
import json
import math
import re
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent
RAW = DATA / "raw"
OPS = RAW / "operators"
CURATED = DATA / "curated"
BUILD = DATA / "build"

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

AIRPORT_CITY_KM = 75  # R4: max distance from an airport to the city it is sold as


def norm(s):
    """Lowercase, strip accents and punctuation: 'Forlì' -> 'forli'."""
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def slug(s):
    return norm(s).replace(" ", "-")


def km(lat1, lon1, lat2, lon2):
    la1, lo1, la2, lo2 = map(math.radians, (lat1, lon1, lat2, lon2))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def http(url, body=None, headers=None, timeout=30, retries=2):
    """GET (or POST JSON when body is given). Returns (status, bytes or None)."""
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": UA, "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            return e.code, None
        except Exception:
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            return None, None
