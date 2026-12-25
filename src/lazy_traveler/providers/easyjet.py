"""easyJet (spike S3). Every flight of one route on one day, with its price. One request per route; the
return is asked only if an outbound exists. Flights leaving a non-euro country come back converted."""

from datetime import UTC, date, datetime
from typing import Any, ClassVar
from urllib.parse import urlencode

from lazy_traveler.providers.base import (
    Destination,
    Fetch,
    FormatChanged,
    Leg,
    Limits,
    Request,
    TripQuery,
    field_of,
    local,
    minutes,
    money,
    stop_map,
)

FARES = "https://www.easyjet.com/api/routepricing/v3/searchfares/GetAllFaresByDate"
BOOK = "https://www.easyjet.com/deeplink"
EURO = frozenset(
    [
        "AT",
        "BE",
        "CY",
        "DE",
        "EE",
        "ES",
        "FI",
        "FR",
        "GR",
        "HR",
        "IE",
        "IT",
        "LT",
        "LU",
        "LV",
        "MT",
        "NL",
        "PT",
        "SI",
        "SK",
        "AD",
        "MC",
        "SM",
        "VA",
        "ME",
        "XK",
    ]
)


def booking_url(frm: str, to: str, day: str) -> str:
    q = {"lang": "EN", "dep": frm, "dest": to, "dd": day, "apax": 1, "cpax": 0, "ipax": 0, "isOneWay": "on",
         "SearchFrom": "SearchPod"}  # fmt: skip
    return f"{BOOK}?{urlencode(q)}"


def params(frm: str, to: str, day: date) -> dict[str, Any]:
    d = day.isoformat()
    return {"departureAirport": frm, "arrivalAirport": to, "currency": "EUR", "departureDateFrom": d,
            "departureDateTo": d}  # fmt: skip


class EasyJet:
    name: ClassVar[str] = "easyjet"
    types: ClassVar[frozenset[str]] = frozenset({"plane"})
    limits: ClassVar[Limits] = Limits(concurrency=4, timeout_s=15, cap=60)  # cap counts routes
    price_kind: ClassVar[str] = "exact"
    hours_server_side: ClassVar[bool] = False

    def plan(self, trip: TripQuery, destinations: list[Destination]) -> list[Request]:
        stops = stop_map(trip, destinations)
        out: list[Request] = []
        for d in destinations:
            for frm, to in d.routes:
                if self.limits.cap is not None and len(out) >= self.limits.cap:
                    return out
                out.append(Request(self.name, f"easyjet|{frm}|{to}|{trip.out_date}", "out",
                                   params(frm, to, trip.out_date), stops, (d.city,), d.routes))  # fmt: skip
        return out

    def follow_up(self, trip: TripQuery, request: Request, legs: list[Leg]) -> list[Request]:
        """An outbound exists: ask the return from that airport to each home airport with a route there
        (out from MXP, back to LIN is allowed)."""
        if request.direction != "out" or not legs:
            return []
        to = request.params["arrivalAirport"]
        homes = sorted({frm for frm, dest in request.routes if dest == to})
        return [
            Request(self.name, f"easyjet|{to}|{home}|{trip.back_date}", "back", params(to, home, trip.back_date),
                    request.stops, request.cities, request.routes)
            for home in homes
        ]  # fmt: skip

    async def run(self, fetch: Fetch, request: Request) -> list[Leg]:
        flights = await fetch.get_json(FARES, params=request.params)
        if not isinstance(flights, list):
            raise FormatChanged("easyjet fares: not a list")
        now = datetime.now(UTC)
        legs = []
        for f in flights:
            frm, to = field_of(f, "departureAirport"), field_of(f, "arrivalAirport")
            a, b = request.stops.get(frm), request.stops.get(to)
            price = f.get("outboundPrice")
            if a is None or b is None or not price:
                continue
            dep, arr = (
                local(field_of(f, "departureDateTime"), a.tz),
                local(field_of(f, "arrivalDateTime"), b.tz),
            )
            legs.append(Leg(
                operator=self.name, type="plane", direction=request.direction, from_city=a.city, to_city=b.city,
                from_hub=a.name, to_hub=b.name, from_code=frm, to_code=to, departure=dep, arrival=arr,
                duration_min=minutes(dep, arr), service=f"U2 {f.get('flightNumber') or ''}".strip(),
                price_eur=money(price), price_kind=self.price_kind,
                converted=bool(a.country) and a.country not in EURO, fee_eur=money(0),
                booking_url=booking_url(frm, to, dep.date().isoformat()), fetched_at=now,
            ))  # fmt: skip
        return legs
