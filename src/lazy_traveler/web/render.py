"""Formatting for the templates: times, prices, links, status chips (docs/UI.md, U2-U3)."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from markupsafe import Markup, escape

from lazy_traveler.providers.base import Leg
from lazy_traveler.search.engine import Snapshot, display
from lazy_traveler.search.models import TYPES, OperatorStatus, SearchInput, Trip

TRENITALIA_SITE = "https://www.trenitalia.com/en.html"
COUNTRIES = {
    "AD": "Andorra", "AE": "United Arab Emirates", "AL": "Albania", "AM": "Armenia", "AT": "Austria",
    "AZ": "Azerbaijan", "BA": "Bosnia and Herzegovina", "BE": "Belgium", "BG": "Bulgaria", "BY": "Belarus",
    "CH": "Switzerland", "CV": "Cape Verde", "CY": "Cyprus", "CZ": "Czechia", "DE": "Germany", "DK": "Denmark",
    "DZ": "Algeria", "EE": "Estonia", "EG": "Egypt", "ES": "Spain", "FI": "Finland", "FR": "France",
    "GB": "United Kingdom", "GE": "Georgia", "GR": "Greece", "HR": "Croatia", "HU": "Hungary", "IE": "Ireland",
    "IL": "Israel", "IS": "Iceland", "IT": "Italy", "JO": "Jordan", "KZ": "Kazakhstan", "LT": "Lithuania",
    "LU": "Luxembourg", "LV": "Latvia", "MA": "Morocco", "MC": "Monaco", "MD": "Moldova", "ME": "Montenegro",
    "MK": "North Macedonia", "MT": "Malta", "NL": "Netherlands", "NO": "Norway", "OM": "Oman", "PL": "Poland",
    "PT": "Portugal", "RO": "Romania", "RS": "Serbia", "SA": "Saudi Arabia", "SE": "Sweden", "SI": "Slovenia",
    "SK": "Slovakia", "SM": "San Marino", "TN": "Tunisia", "TR": "Türkiye", "UA": "Ukraine", "UZ": "Uzbekistan",
    "XK": "Kosovo",
}  # fmt: skip
PROBLEM_STATES = {"partial", "unavailable", "blocked", "disabled", "time_limit", "budget"}
FAILED_STATES = {"unavailable", "blocked", "disabled"}


def country_name(code: str) -> str:
    return COUNTRIES.get(code, code)


def euro(value: Decimal) -> str:
    return f"€{value:.2f}"


def day(dt: datetime) -> str:
    return f"{dt:%a} {dt.day}"


def leg_time(leg: Leg) -> Markup:
    """'Sun 14 · 09:30 → 11:10'; the arrival day in bold when it is another day; no arrival for Wizz Air."""
    dep = leg.departure
    text = escape(f"{day(dep)} · {dep:%H:%M}")
    if leg.arrival is None:
        return text
    arr = leg.arrival
    if arr.date() != dep.date():
        return text + Markup(" → <b>{}</b> {}").format(day(arr), f"{arr:%H:%M}")
    return text + escape(f" → {arr:%H:%M}")


def price_label(leg: Leg) -> str:
    if leg.price_kind == "from":
        return f"from {euro(leg.price_eur)}"
    if leg.converted:
        return f"≈ {euro(leg.price_eur)}"
    return euro(leg.price_eur)


def link(leg: Leg) -> tuple[str, str]:
    """(url, tooltip) for the price link."""
    if leg.booking_url is None:
        train = f" {leg.service}" if leg.service else ""
        return TRENITALIA_SITE, f"No direct link: search train{train} on trenitalia.com"
    if leg.price_kind == "from":
        return leg.booking_url, f"Cheapest {display(leg.operator)} fare that day"
    if leg.converted:
        return (
            leg.booking_url,
            "Converted from another currency: the booking site may charge a little more or less",
        )
    return leg.booking_url, f"Book on {display(leg.operator)}"


def operator_label(leg: Leg) -> str:
    return f"{display(leg.operator)} {leg.service}".strip()


def checked_ago(trip: Trip, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    oldest = min(trip.out.fetched_at, trip.back.fetched_at)
    minutes = int((now - oldest).total_seconds() // 60)
    return "checked just now" if minutes < 1 else f"checked {minutes} min ago"


def fee_note(trip: Trip) -> str:
    return f"incl. {euro(trip.fees_eur)} FlixBus fee" if trip.fees_eur else ""


def chip(st: OperatorStatus, final: bool) -> tuple[str, str]:
    """(css class, text) for an operator chip."""
    name = display(st.operator)
    if st.state in PROBLEM_STATES and (final or st.state in FAILED_STATES):
        return "bad", st.message(name)
    if not final and len(st.checked) < st.destinations:
        return "run", f"{name} {len(st.checked)} of {st.destinations}"
    return "ok", name  # the ✓ and … marks come from the CSS


def shown(statuses: list[OperatorStatus]) -> list[OperatorStatus]:
    """Operators with something to check from this city, or a problem worth telling."""
    return [st for st in statuses if st.destinations or st.state in PROBLEM_STATES]


def progress(snap: Snapshot) -> int:
    """Percent of planned destinations checked, over all operators."""
    if snap.final:
        return 100
    total = sum(st.destinations for st in snap.statuses)
    done = sum(min(len(st.checked), st.destinations) for st in snap.statuses)
    return round(100 * done / total) if total else 0


def all_failed(snap: Snapshot) -> bool:
    return bool(snap.statuses) and all(st.state in FAILED_STATES for st in snap.statuses)


def query_string(s: SearchInput, origin_name: str) -> str:
    """The search as a URL, leaving out parameters at their default (U5)."""
    q: dict[str, str] = {"from": origin_name, "out": s.out_date.isoformat(), "back": s.back_date.isoformat()}
    if s.out_hours != (0, 24):
        q["out_from"], q["out_to"] = map(str, s.out_hours)
    if s.back_hours != (0, 24):
        q["back_from"], q["back_to"] = map(str, s.back_hours)
    if s.min_km:
        q["min_km"] = str(s.min_km)
    if s.types != frozenset(TYPES):
        q["types"] = ",".join(t for t in TYPES if t in s.types)
    if s.max_results != 20:
        q["max"] = str(s.max_results)
    return urlencode(q)


def form_values(params: Mapping[str, str | Sequence[str]], default_max: int) -> dict[str, Any]:
    """What the form shows: the submitted values (also after an error), else the defaults."""

    def one(name: str, default: str = "") -> str:
        v = params.get(name)
        if v is None:
            return default
        return v if isinstance(v, str) else (v[0] if v else default)

    raw_types = params.get("types")
    if raw_types is None:
        types = set(TYPES)
    else:
        values = [raw_types] if isinstance(raw_types, str) else list(raw_types)
        types = {t for v in values for t in v.split(",")}
    return {
        "from": one("from"), "out": one("out"), "back": one("back"),
        "out_from": one("out_from", "0") or "0", "out_to": one("out_to", "24") or "24",
        "back_from": one("back_from", "0") or "0", "back_to": one("back_to", "24") or "24",
        "min_km": one("min_km", "0") or "0", "max": one("max", str(default_max)) or str(default_max),
        "types": types,
    }  # fmt: skip


def hours_text(lo: str, hi: str) -> str:
    a, b = int(lo or 0), int(hi or 24)
    return "any time" if (a, b) == (0, 24) else f"{a:02d}:00 – {b:02d}:00"


HELPERS = {
    "country_name": country_name, "euro": euro, "leg_time": leg_time, "price_label": price_label,
    "link": link, "operator_label": operator_label, "checked_ago": checked_ago, "fee_note": fee_note,
    "chip": chip, "shown": shown, "progress": progress, "all_failed": all_failed, "hours_text": hours_text, "display": display,
}  # fmt: skip
