"""The provider adapter interface (docs/SEARCH.md, P1) and the connection model (P2)."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar, Protocol
from zoneinfo import ZoneInfo

Hours = tuple[int, int]  # whole hours, from < to, 0-24
ANY_TIME: Hours = (0, 24)


# --- errors: one type each, so the engine can react (P6) ---------------------------------------------


class ProviderError(Exception):
    """Base class. `operator` is filled in by the HTTP client."""

    operator: str = ""


class Blocked(ProviderError):
    """403, 429 or a challenge page. The circuit breaker stops sending for a while."""


class Timeout(ProviderError):
    """No answer in time, after the retry."""


class Unavailable(ProviderError):
    """5xx or a network error, after the retry."""


class FormatChanged(ProviderError):
    """The answer does not parse as expected: the adapter needs a code change."""


# --- what a search asks for ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Stop:
    """One operator code at a city: an airport, a station or a FlixBus city."""

    code: str
    name: str  # "Milan Malpensa", "Roma Termini", "Milan"
    city: str  # city.id
    tz: str  # IANA time zone, for operators that give local times without an offset
    country: str = ""  # ISO 3166 alpha-2, upper case


@dataclass(frozen=True)
class Destination:
    city: str
    stops: tuple[Stop, ...]  # this operator's codes there
    distance_km: float
    routes: tuple[tuple[str, str], ...] = ()  # (origin code, destination code) pairs from the route table
    indicative_eur: Decimal | None = None  # FlixBus min price from the route network


@dataclass(frozen=True)
class TripQuery:
    origin_city: str
    origin_stops: tuple[Stop, ...]  # this operator's codes at the starting city
    out_date: date
    back_date: date
    out_hours: Hours = ANY_TIME
    back_hours: Hours = ANY_TIME


@dataclass(frozen=True)
class Request:
    """One request to an operator. `key` identifies it for the price cache and for sharing identical
    requests in flight (P5); it includes the hours only for operators that filter by hour themselves."""

    operator: str
    key: str
    direction: str  # out | back | both
    params: Mapping[str, Any]
    stops: Mapping[str, Stop] = field(default_factory=dict, compare=False)  # code -> stop, to build legs
    cities: tuple[str, ...] = ()  # destination cities this request covers (for "18 of 25 checked")
    routes: tuple[tuple[str, str], ...] = field(default=(), compare=False)  # the destination's route pairs


# --- what comes back ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Leg:
    operator: str
    type: str  # plane | train | bus
    direction: str  # out | back
    from_city: str
    to_city: str
    from_hub: str
    to_hub: str
    from_code: str  # operator code of each end, for booking links and checks
    to_code: str
    departure: datetime  # aware, local time zone of the departure
    arrival: datetime | None  # aware; None when the operator doesn't say (Wizz Air timetable)
    duration_min: int | None
    service: str  # flight, train or ride number; "" if unknown
    price_eur: Decimal  # per adult, before booking fees
    price_kind: str  # exact | from
    converted: bool  # the operator converted it from another currency (P8)
    fee_eur: Decimal  # FlixBus booking fee; 0 for the others
    booking_url: str | None
    fetched_at: datetime


@dataclass(frozen=True)
class Limits:
    """Per operator, start values from docs/SEARCH.md (P4)."""

    concurrency: int = 3
    timeout_s: float = 15
    cap: int | None = None  # destinations per search; None = no cap
    max_pages: int = 1


class Fetch(Protocol):
    """What an adapter uses to talk to its operator (lazy_traveler.providers.http.OperatorClient)."""

    async def get_json(self, url: str, *, params: Mapping[str, Any] | None = None,
                       headers: Mapping[str, str] | None = None) -> Any: ...  # fmt: skip

    async def post_json(self, url: str, body: Any, *, headers: Mapping[str, str] | None = None,
                        accept: frozenset[int] = frozenset()) -> tuple[int, Any]: ...  # fmt: skip

    async def get_text(self, url: str, *, headers: Mapping[str, str] | None = None) -> str: ...


class Provider(Protocol):
    name: ClassVar[str]
    types: ClassVar[frozenset[str]]
    limits: ClassVar[Limits]
    price_kind: ClassVar[str]  # exact | from
    hours_server_side: ClassVar[bool]  # the operator filters by hour (the cache key includes the hours)

    def plan(self, trip: TripQuery, destinations: list[Destination]) -> list[Request]:
        """The first requests for a search, most useful first."""
        ...

    def follow_up(self, trip: TripQuery, request: Request, legs: list[Leg]) -> list[Request]:
        """Requests that depend on an answer: easyJet, FlixBus and Trenitalia ask for the return only if
        an outbound exists; Ryanair asks for returns per country of the outbound destinations."""
        ...

    async def run(self, fetch: Fetch, request: Request) -> list[Leg]:
        """Send one request and parse it. No service that day is an empty list, not an error."""
        ...


# --- helpers for adapters -----------------------------------------------------------------------------


def stop_map(trip: TripQuery, destinations: list[Destination]) -> dict[str, Stop]:
    stops = {s.code: s for d in destinations for s in d.stops}
    stops.update({s.code: s for s in trip.origin_stops})
    return stops


def capped(destinations: list[Destination], limits: Limits) -> list[Destination]:
    """The engine orders destinations (P4); adapters with a cap take the first ones."""
    return destinations if limits.cap is None else destinations[: limits.cap]


def money(value: Any) -> Decimal:
    if value is None:
        raise FormatChanged("price missing")
    return Decimal(str(value)).quantize(Decimal("0.01"))


def local(naive_iso: str, tz: str) -> datetime:
    """'2027-02-14T08:15:00' in the stop's time zone."""
    try:
        dt = datetime.fromisoformat(naive_iso)
    except (TypeError, ValueError) as e:
        raise FormatChanged(f"bad time {naive_iso!r}") from e
    return dt if dt.tzinfo else dt.replace(tzinfo=ZoneInfo(tz))


def aware(iso: str) -> datetime:
    """An ISO time with its own offset: '2027-02-14T00:30:00+01:00'."""
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError) as e:
        raise FormatChanged(f"bad time {iso!r}") from e
    if dt.tzinfo is None:
        raise FormatChanged(f"time without offset {iso!r}")
    return dt


def minutes(a: datetime, b: datetime | None) -> int | None:
    return round((b - a).total_seconds() / 60) if b else None


def in_hours(dt: datetime, hours: Hours) -> bool:
    """Departure inside [from, to): 08-14 keeps 08:00 and 13:59; 0-24 keeps the whole day."""
    lo, hi = hours
    return lo * 60 <= dt.hour * 60 + dt.minute < hi * 60


def field_of(obj: Any, *path: str | int) -> Any:
    for key in path:
        try:
            obj = obj[key]
        except (KeyError, IndexError, TypeError) as e:
            raise FormatChanged(f"missing {'.'.join(map(str, path))}") from e
    return obj
