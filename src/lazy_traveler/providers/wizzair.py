"""Wizz Air (spike S2). The exact flight search is behind bot protection and is not used. The timetable
gives, per route and day, the cheapest price and the departure times: one request per destination for
outbound and return together. So the price is a "from" price, and arrival times are unknown."""

import re
import time
from datetime import UTC, datetime
from typing import ClassVar

from lazy_traveler.net import HTML, WIZZ_HEADERS
from lazy_traveler.providers.base import (
    Destination,
    Fetch,
    FormatChanged,
    Leg,
    Limits,
    Request,
    TripQuery,
    capped,
    field_of,
    local,
    money,
    stop_map,
)

HOME = "https://wizzair.com/en-gb"
TIMETABLE = "https://be.wizzair.com/{version}/Api/search/timetable"
BOOK = "https://wizzair.com/en-gb/booking/select-flight/{frm}/{to}/{day}/null/1/0/0/null"
VERSION = re.compile(r"be\.wizzair\.com/([0-9.]+)")
VERSION_TTL_S = 3600  # the API path changes with every site release


class WizzAir:
    name: ClassVar[str] = "wizzair"
    types: ClassVar[frozenset[str]] = frozenset({"plane"})
    limits: ClassVar[Limits] = Limits(concurrency=3, timeout_s=15, cap=80)
    price_kind: ClassVar[str] = "from"
    hours_server_side: ClassVar[bool] = False

    def __init__(self) -> None:
        self._version: tuple[str, float] | None = None

    def plan(self, trip: TripQuery, destinations: list[Destination]) -> list[Request]:
        stops = stop_map(trip, destinations)
        out = []
        for d in capped(destinations, self.limits):
            if not d.routes:
                continue
            frm, to = sorted(d.routes)[0]  # asking for BGY also returns MXP flights (same metropolitan area)
            body = {"flightList": [
                {"departureStation": frm, "arrivalStation": to, "from": trip.out_date.isoformat(),
                 "to": trip.out_date.isoformat()},
                {"departureStation": to, "arrivalStation": frm, "from": trip.back_date.isoformat(),
                 "to": trip.back_date.isoformat()},
            ], "priceType": "regular", "adultCount": 1, "childCount": 0, "infantCount": 0}  # fmt: skip
            key = f"wizzair|{frm}|{to}|{trip.out_date}|{trip.back_date}"
            out.append(Request(self.name, key, "both", {"body": body}, stops, (d.city,), d.routes))
        return out

    def follow_up(self, trip: TripQuery, request: Request, legs: list[Leg]) -> list[Request]:
        return []

    async def version(self, fetch: Fetch) -> str:
        if self._version and time.monotonic() - self._version[1] < VERSION_TTL_S:
            return self._version[0]
        m = VERSION.search(await fetch.get_text(HOME, headers=HTML))
        if not m:
            raise FormatChanged("wizzair: API version not found on the home page")
        self._version = (m.group(1), time.monotonic())
        return m.group(1)

    async def run(self, fetch: Fetch, request: Request) -> list[Leg]:
        url = TIMETABLE.format(version=await self.version(fetch))
        _, data = await fetch.post_json(url, request.params["body"], headers=WIZZ_HEADERS)
        now = datetime.now(UTC)
        legs = []
        for direction, key in (("out", "outboundFlights"), ("back", "returnFlights")):
            for f in field_of(data, key) or []:
                frm, to = field_of(f, "departureStation"), field_of(f, "arrivalStation")
                a, b = request.stops.get(frm), request.stops.get(to)
                # show the higher price until it is checked which one a non-member pays (P8)
                amount = (f.get("originalPrice") or {}).get("amount") or (f.get("price") or {}).get("amount")
                if a is None or b is None or not amount:
                    continue
                for t in field_of(f, "departureDates"):
                    dep = local(t, a.tz)
                    legs.append(Leg(
                        operator=self.name, type="plane", direction=direction, from_city=a.city, to_city=b.city,
                        from_hub=a.name, to_hub=b.name, from_code=frm, to_code=to, departure=dep, arrival=None,
                        duration_min=None, service="", price_eur=money(amount), price_kind=self.price_kind,
                        converted=False, fee_eur=money(0),
                        booking_url=BOOK.format(frm=frm, to=to, day=dep.date().isoformat()), fetched_at=now,
                    ))  # fmt: skip
        return legs
