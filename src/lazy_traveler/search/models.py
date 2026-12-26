"""A search, its results and the per-operator status (docs/SEARCH.md, P2-P6)."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from lazy_traveler.providers.base import ANY_TIME, Hours, Leg

TYPES = ("plane", "train", "bus")
DEFAULT_MAX_RESULTS = 40
DEFAULT_MIN_KM = 100  # skips the next town over; 0 must be asked for


@dataclass(frozen=True)
class SearchInput:
    """A validated search (P7)."""

    origin: str  # city.id of a starting city
    out_date: date
    back_date: date
    out_hours: Hours = ANY_TIME
    back_hours: Hours = ANY_TIME
    min_km: int = DEFAULT_MIN_KM
    types: frozenset[str] = frozenset(TYPES)
    max_results: int = DEFAULT_MAX_RESULTS
    dest: str | None = None  # city.id; None = anywhere (the default)
    one_way: bool = False  # no return: back_date equals out_date and is not used


@dataclass(frozen=True)
class Trip:
    """One result row: an outbound and (unless one-way) a return leg between the same two cities."""

    city: str
    city_name: str
    country: str
    distance_km: float
    out: Leg
    back: Leg | None  # None on a one-way search
    total_eur: Decimal  # both prices plus booking fees
    fees_eur: Decimal

    @property
    def legs(self) -> tuple[Leg, ...]:
        return (self.out,) if self.back is None else (self.out, self.back)

    @property
    def operators(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(leg.operator for leg in self.legs))

    @property
    def types(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(leg.type for leg in self.legs))

    @property
    def travel_min(self) -> int:
        """For ties: total time on board; unknown durations (Wizz Air) count as long."""
        return sum(leg.duration_min if leg.duration_min is not None else 24 * 60 for leg in self.legs)


@dataclass
class OperatorStatus:
    """What happened to one operator in one search, for the line under the results (P6)."""

    operator: str
    destinations: int = 0  # destination cities planned
    checked: set[str] = field(default_factory=set)  # cities with at least one answered request
    requests: int = 0  # requests sent (cache hits not counted)
    cached: int = 0
    failed: int = 0
    skipped: int = 0  # not sent: budget or time limit
    state: str = "ok"  # ok | partial | unavailable | blocked | disabled | time_limit | budget
    error: str = ""

    def message(self, display: str) -> str:
        if self.state == "blocked":
            return f"{display} is not answering right now (blocked)"
        if self.state == "disabled":
            return f"{display} is unavailable until fixed"
        if self.state == "unavailable":
            return f"{display} is unavailable right now"
        if self.state in ("partial", "time_limit", "budget"):
            why = {"time_limit": "time limit", "budget": "request limit", "partial": "some requests failed"}
            return f"{display}: {len(self.checked)} of {self.destinations} destinations checked ({why[self.state]})"
        return display
