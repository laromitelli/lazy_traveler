"""Input validation (P7). The same rules run in the page; these are the ones that count."""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from lazy_traveler.cities import Origins
from lazy_traveler.search.models import DEFAULT_MAX_RESULTS, DEFAULT_MIN_KM, TYPES, SearchInput

MAX_DAYS_AHEAD = 365
MAX_KM = 3000
TZ = ZoneInfo("Europe/Rome")


class Invalid(Exception):
    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


def today_in_italy() -> date:
    return datetime.now(TZ).date()


def _int(raw: str | None, default: int) -> int:
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def validate(params: Mapping[str, str | Sequence[str]], origins: Origins, *, max_cap: int = 100,
             today: date | None = None, destinations: Origins | None = None) -> SearchInput:  # fmt: skip
    """Raise Invalid with a message per field, or return the search."""
    errors: dict[str, str] = {}
    today = today or today_in_italy()

    def one(name: str) -> str | None:
        v = params.get(name)
        if v is None or isinstance(v, str):
            return v
        return v[0] if v else None

    # starting city: an id from the autocomplete, or text that matches exactly one city
    origin = None
    text = (one("from") or "").strip()
    if not text:
        errors["from"] = "Choose a starting city."
    else:
        city = origins.by_id.get(text) or origins.find(text)
        if city is None:
            errors["from"] = "Choose a starting city from the list."
        else:
            origin = city.id

    # optional destination: any city a route reaches
    dest = None
    to_text = (one("to") or "").strip()
    if to_text:
        places = destinations or origins
        place = places.by_id.get(to_text) or places.find(to_text)
        if place is None:
            errors["to"] = "Choose a destination from the list."
        elif place.id == origin:
            errors["to"] = "The destination is the starting city."
        else:
            dest = place.id

    one_way = (one("oneway") or "").strip().lower() in ("1", "on", "true", "yes")
    dates: dict[str, date] = {}
    for name, label in (("out", "departure"), ("back", "return")):
        if name == "back" and one_way:
            continue
        raw = (one(name) or "").strip()
        if not raw:
            errors[name] = f"Choose a {label} date."
            continue
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            errors[name] = f"The {label} date is not a date."
            continue
        if d < today:
            errors[name] = f"The {label} date is in the past."
        elif d > today + timedelta(days=MAX_DAYS_AHEAD):
            errors[name] = f"The {label} date is more than a year away."
        else:
            dates[name] = d
    if one_way and "out" in dates:
        dates["back"] = dates["out"]
    if "out" in dates and "back" in dates and dates["back"] < dates["out"]:
        errors["back"] = "The return date is before the departure."

    hours: dict[str, tuple[int, int]] = {}
    for prefix, label in (("out", "Leave between"), ("back", "Come back between")):
        if prefix == "back" and one_way:
            hours["back"] = (0, 24)
            continue
        try:
            lo, hi = _int(one(f"{prefix}_from"), 0), _int(one(f"{prefix}_to"), 24)
        except ValueError:
            errors[f"{prefix}_from"] = f"{label}: whole hours only."
            continue
        if not (0 <= lo < hi <= 24):
            errors[f"{prefix}_from"] = f"{label}: the start must be before the end, from 0 to 24."
        else:
            hours[prefix] = (lo, hi)
    if (
        not one_way and "out" in dates and "back" in dates and dates["out"] == dates["back"]
        and "out" in hours and "back" in hours and hours["back"][1] <= hours["out"][0]
    ):  # fmt: skip
        errors["back_from"] = "Same-day return: the return hours must end after the departure hours start."

    try:
        min_km = _int(one("min_km"), DEFAULT_MIN_KM)
        if not 0 <= min_km <= MAX_KM:
            errors["min_km"] = f"The minimum distance must be from 0 to {MAX_KM} km."
    except ValueError:
        errors["min_km"] = "The minimum distance must be a whole number."
        min_km = DEFAULT_MIN_KM

    raw_types = params.get("types")
    if raw_types is None:
        types = set(TYPES)
    else:
        values = [raw_types] if isinstance(raw_types, str) else list(raw_types)
        types = {t.strip() for v in values for t in v.split(",") if t.strip()}
        if not types:
            errors["types"] = "Choose at least one: plane, train or bus."
        elif bad := types - set(TYPES):
            errors["types"] = f"Unknown transport: {', '.join(sorted(bad))}."

    try:
        max_results = _int(one("max"), DEFAULT_MAX_RESULTS)
        if not 1 <= max_results <= max_cap:
            errors["max"] = f"Results must be from 1 to {max_cap}."
    except ValueError:
        errors["max"] = "Results must be a whole number."
        max_results = DEFAULT_MAX_RESULTS

    if errors:
        raise Invalid(errors)
    assert origin is not None
    return SearchInput(origin, dates["out"], dates["back"], hours["out"], hours["back"], min_km,
                       frozenset(types), max_results, dest, one_way)  # fmt: skip
