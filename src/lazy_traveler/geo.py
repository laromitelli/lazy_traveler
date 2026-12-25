"""Text and distance helpers shared by the reference data, routes and search."""

import math
import re
import unicodedata

# words that mark a stop as an airport, matched on norm()-ed names
AIRPORT_WORDS = re.compile(r"\b(airport|aeroporto|aeropuerto|aeroport|flughafen|lotnisko|letiste)\b")


def norm(text: str) -> str:
    """Lowercase, strip accents and punctuation: 'Forlì' -> 'forli', "L'Aquila" -> 'l aquila'."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def slug(text: str) -> str:
    return norm(text).replace(" ", "-")


def km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (haversine) distance in kilometres (R6)."""
    la1, lo1, la2, lo2 = map(math.radians, (lat1, lon1, lat2, lon2))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))
