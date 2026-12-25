"""Trenitalia (spike S4). One search per destination and direction, starting at the hour range start and
paging (10 trains a page) until past its end, at most 3 pages. Only direct, SALEABLE trains; FrecciaLink
and replacement buses are dropped. No booking deep link yet."""

import re
from datetime import UTC, date, datetime
from typing import Any, ClassVar

from lazy_traveler.providers.base import (
    Destination,
    Fetch,
    FormatChanged,
    Hours,
    Leg,
    Limits,
    Request,
    TripQuery,
    aware,
    capped,
    field_of,
    minutes,
    money,
    stop_map,
)

SOLUTIONS = "https://www.lefrecce.it/Channels.Website.BFF.WEB/website/ticket/solutions"
BUS = re.compile(r"bus|link", re.I)
PAGE = 10


def body(frm: str, to: str, day: date, start_hour: int, offset: int) -> dict[str, Any]:
    return {
        "departureLocationId": int(frm), "arrivalLocationId": int(to),
        "departureTime": f"{day.isoformat()}T{start_hour:02d}:00:00.000", "adults": 1, "children": 0,
        "criteria": {"frecceOnly": False, "regionalOnly": False, "intercityOnly": False, "tourismOnly": False,
                     "noChanges": True, "order": "DEPARTURE_DATE", "offset": offset, "limit": PAGE},
        "advancedSearchRequest": {"bestFare": False, "bikeFilter": False},
    }  # fmt: skip


class Trenitalia:
    name: ClassVar[str] = "trenitalia"
    types: ClassVar[frozenset[str]] = frozenset({"train"})
    limits: ClassVar[Limits] = Limits(concurrency=3, timeout_s=20, cap=25, max_pages=3)
    price_kind: ClassVar[str] = "exact"
    hours_server_side: ClassVar[bool] = True  # the start time sets the first page

    def _request(self, frm: str, to: str, day: date, hours: Hours, direction: str, base: Request | None,
                 **kw: Any) -> Request:  # fmt: skip
        key = f"trenitalia|{frm}|{to}|{day}|{hours[0]}-{hours[1]}"
        params = {"from": frm, "to": to, "day": day.isoformat(), "hours": hours}
        if base is not None:
            kw = {"stops": base.stops, "cities": base.cities, "routes": base.routes}
        return Request(self.name, key, direction, params, **kw)

    def plan(self, trip: TripQuery, destinations: list[Destination]) -> list[Request]:
        stops = stop_map(trip, destinations)
        return [
            self._request(frm, to, trip.out_date, trip.out_hours, "out", None, stops=stops, cities=(d.city,),
                          routes=d.routes)
            for d in capped(destinations, self.limits)
            for frm, to in d.routes
        ]  # fmt: skip

    def follow_up(self, trip: TripQuery, request: Request, legs: list[Leg]) -> list[Request]:
        if request.direction != "out" or not legs:
            return []
        p = request.params
        return [self._request(p["to"], p["from"], trip.back_date, trip.back_hours, "back", request)]

    async def run(self, fetch: Fetch, request: Request) -> list[Leg]:
        p = request.params
        a, b = request.stops[p["from"]], request.stops[p["to"]]
        day, (lo, hi) = date.fromisoformat(p["day"]), p["hours"]
        now = datetime.now(UTC)
        legs: list[Leg] = []
        for page in range(self.limits.max_pages):
            status, data = await fetch.post_json(SOLUTIONS, body(p["from"], p["to"], day, lo, page * PAGE),
                                                 accept=frozenset({400}))  # fmt: skip
            if status == 400:
                if isinstance(data, dict) and data.get("type") == "ERROR":
                    break  # "There are no travel solutions": no train that day
                raise FormatChanged("trenitalia: unexpected 400 answer")
            sols = [field_of(s, "solution") for s in data.get("solutions") or []]
            for s in sols:
                leg = self._leg(s, request, a.city, b.city, now)
                if leg and leg.departure.date() == day:
                    legs.append(leg)
            # results come ordered by departure (not strictly): stop once the page ends past the range
            last = aware(field_of(sols[-1], "departureTime")) if sols else None
            past_end = last is None or last.date() != day or last.hour >= hi
            if len(sols) < PAGE or past_end:
                break
        return legs

    def _leg(self, s: dict[str, Any], request: Request, from_city: str, to_city: str,
             now: datetime) -> Leg | None:  # fmt: skip
        nodes = s.get("nodes") or []
        price = (s.get("price") or {}).get("amount")
        if len(nodes) != 1 or s.get("status") != "SALEABLE" or price is None:
            return None
        train = nodes[0].get("train") or {}
        if BUS.search(train.get("trainCategory") or ""):
            return None
        dep, arr = aware(field_of(s, "departureTime")), aware(field_of(s, "arrivalTime"))
        p = request.params
        return Leg(
            operator=self.name, type="train", direction=request.direction, from_city=from_city, to_city=to_city,
            from_hub=str(field_of(s, "origin")), to_hub=str(field_of(s, "destination")), from_code=p["from"],
            to_code=p["to"], departure=dep, arrival=arr, duration_min=minutes(dep, arr),
            service=f"{train.get('acronym', '')} {train.get('name', '')}".strip(), price_eur=money(price),
            price_kind=self.price_kind, converted=False, fee_eur=money(0), booking_url=None, fetched_at=now,
        )  # fmt: skip
