"""FlixBus (spike S6). One search per destination and direction, direct rides only. FlixTrain rides are
trains. The €1.39 platform fee is per booking and is kept apart from the price."""

from datetime import UTC, date, datetime
from typing import Any, ClassVar
from urllib.parse import urlencode

from lazy_traveler.geo import AIRPORT_WORDS, norm
from lazy_traveler.providers.base import (
    Destination,
    Fetch,
    Leg,
    Limits,
    Request,
    Stop,
    TripQuery,
    aware,
    capped,
    field_of,
    minutes,
    money,
    stop_map,
)

SEARCH = "https://global.api.flixbus.com/search/service/v4/search"
BOOK = "https://shop.flixbus.ie/search"


def ddmmyyyy(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def params(frm: str, to: str, day: date) -> dict[str, Any]:
    return {"from_city_id": frm, "to_city_id": to, "departure_date": ddmmyyyy(day), "products": '{"adult":1}',
            "currency": "EUR", "locale": "en", "search_by": "cities", "include_after_midnight_rides": 1}  # fmt: skip


def booking_url(frm: str, to: str, day: date) -> str:
    q = {"departureCity": frm, "arrivalCity": to, "rideDate": ddmmyyyy(day), "adult": 1}
    return f"{BOOK}?{urlencode(q)}"


class FlixBus:
    name: ClassVar[str] = "flixbus"
    types: ClassVar[frozenset[str]] = frozenset({"bus", "train"})
    limits: ClassVar[Limits] = Limits(concurrency=4, timeout_s=15, cap=80)
    price_kind: ClassVar[str] = "exact"
    hours_server_side: ClassVar[bool] = False

    def plan(self, trip: TripQuery, destinations: list[Destination]) -> list[Request]:
        stops = stop_map(trip, destinations)
        out = []
        for d in capped(destinations, self.limits):
            if not d.routes:
                continue
            frm, to = best_route(d.routes, stops)
            out.append(Request(self.name, f"flixbus|{frm}|{to}|{trip.out_date}", "out",
                               params(frm, to, trip.out_date), stops, (d.city,), d.routes))  # fmt: skip
        return out

    def follow_up(self, trip: TripQuery, request: Request, legs: list[Leg]) -> list[Request]:
        if request.direction != "out" or not legs:
            return []
        frm, to = request.params["from_city_id"], request.params["to_city_id"]
        return [Request(self.name, f"flixbus|{to}|{frm}|{trip.back_date}", "back",
                        params(to, frm, trip.back_date), request.stops, request.cities, request.routes)]  # fmt: skip

    async def run(self, fetch: Fetch, request: Request) -> list[Leg]:
        data = await fetch.get_json(SEARCH, params=request.params)
        frm, to = request.params["from_city_id"], request.params["to_city_id"]
        a, b = request.stops[frm], request.stops[to]
        day = datetime.strptime(request.params["departure_date"], "%d.%m.%Y").date()
        stations: dict[str, Any] = data.get("stations") or {}
        now = datetime.now(UTC)
        legs = []
        for trip in field_of(data, "trips"):
            for r in (field_of(trip, "results") or {}).values():
                if r.get("status") != "available" or len(r.get("legs") or []) != 1:
                    continue  # sold out, or a connection with a change
                dep, arr = aware(field_of(r, "departure", "date")), aware(field_of(r, "arrival", "date"))
                if dep.date() != day:
                    continue  # "after midnight" rides belong to the next day's search
                price = field_of(r, "price")
                total = money(field_of(price, "total"))
                with_fee = price.get("total_with_platform_fee")
                means = field_of(r, "legs", 0, "means_of_transport")
                legs.append(Leg(
                    operator=self.name, type="bus" if means == "bus" else "train", direction=request.direction,
                    from_city=a.city, to_city=b.city,
                    from_hub=station(stations, r["departure"].get("station_id"), a.name),
                    to_hub=station(stations, r["arrival"].get("station_id"), b.name),
                    from_code=frm, to_code=to, departure=dep, arrival=arr, duration_min=minutes(dep, arr),
                    service="", price_eur=total, price_kind=self.price_kind, converted=False,
                    fee_eur=money(with_fee) - total if with_fee is not None else money("1.39"),
                    booking_url=booking_url(frm, to, day), fetched_at=now,
                ))  # fmt: skip
        return legs


def best_route(routes: tuple[tuple[str, str], ...], stops: dict[str, Stop]) -> tuple[str, str]:
    """One route per destination (2 requests, P4): the city's own code before an airport stop
    ('Rome' before 'Rome Fiumicino Airport'), which the route network also links to the city."""

    def airport(code: str) -> bool:
        stop = stops.get(code)
        return bool(stop and AIRPORT_WORDS.search(norm(stop.name)))

    return min(routes, key=lambda r: (airport(r[0]) or airport(r[1]), r))


def station(stations: dict[str, Any], station_id: str | None, default: str) -> str:
    s = stations.get(station_id or "")
    return str(s["name"]) if isinstance(s, dict) and s.get("name") else default
