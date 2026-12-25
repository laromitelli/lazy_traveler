"""Ryanair (spike S1). Outbound: the cheapest fare to every destination of a home airport in one request.
Return: one request per destination country and home airport. Ryanair applies the hour range itself."""

from datetime import UTC, date, datetime
from typing import Any, ClassVar
from urllib.parse import urlencode

from lazy_traveler.providers.base import (
    Destination,
    Fetch,
    Hours,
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

FARES = "https://services-api.ryanair.com/farfnd/v4/oneWayFares"
BOOK = "https://www.ryanair.com/gb/en/trip/flights/select"


def hhmm(h: int) -> str:
    return "23:59" if h >= 24 else f"{h:02d}:00"


def booking_url(frm: str, to: str, day: str) -> str:
    q = {"adults": 1, "teens": 0, "children": 0, "infants": 0, "dateOut": day, "isConnectedFlight": "false",
         "isReturn": "false", "discount": 0, "originIata": frm, "destinationIata": to}  # fmt: skip
    return f"{BOOK}?{urlencode(q)}"


def flight_number(raw: str) -> str:
    """'FR6182' -> 'FR 6182'."""
    return f"{raw[:2]} {raw[2:]}" if len(raw) > 2 and raw[:2].isalpha() else raw


class Ryanair:
    name: ClassVar[str] = "ryanair"
    types: ClassVar[frozenset[str]] = frozenset({"plane"})
    limits: ClassVar[Limits] = Limits(concurrency=3, timeout_s=15)
    price_kind: ClassVar[str] = "exact"
    hours_server_side: ClassVar[bool] = True

    @staticmethod
    def params(day: date, hours: Hours, **filters: str) -> dict[str, Any]:
        p: dict[str, Any] = {"currency": "EUR", "market": "en-gb", "language": "en", "adultPaxCount": 1,
                             "outboundDepartureDateFrom": day.isoformat(),
                             "outboundDepartureDateTo": day.isoformat(), **filters}  # fmt: skip
        if hours != (0, 24):
            p["outboundDepartureTimeFrom"], p["outboundDepartureTimeTo"] = hhmm(hours[0]), hhmm(hours[1])
        return p

    def plan(self, trip: TripQuery, destinations: list[Destination]) -> list[Request]:
        stops, cities = stop_map(trip, destinations), tuple(d.city for d in destinations)
        h = trip.out_hours
        return [
            Request(self.name, f"ryanair|{o.code}|*|{trip.out_date}|{h[0]}-{h[1]}", "out",
                    self.params(trip.out_date, h, departureAirportIataCode=o.code), stops, cities)
            for o in trip.origin_stops
        ]  # fmt: skip

    def follow_up(self, trip: TripQuery, request: Request, legs: list[Leg]) -> list[Request]:
        """Returns: one request per (country of a destination found, home airport). Each outbound request
        asks for its own countries; the engine drops repeated keys."""
        if request.direction != "out":
            return []
        countries = sorted({request.stops[leg.to_code].country.lower() for leg in legs} - {""})
        h = trip.back_hours
        return [
            Request(self.name, f"ryanair|{c}|{o.code}|{trip.back_date}|{h[0]}-{h[1]}", "back",
                    self.params(trip.back_date, h, departureCountryCode=c, arrivalAirportIataCode=o.code),
                    request.stops, request.cities)
            for c in countries
            for o in trip.origin_stops
        ]  # fmt: skip

    async def run(self, fetch: Fetch, request: Request) -> list[Leg]:
        data = await fetch.get_json(FARES, params=request.params)
        now = datetime.now(UTC)
        legs = []
        for f in field_of(data, "fares"):
            o = field_of(f, "outbound")
            frm, to = field_of(o, "departureAirport", "iataCode"), field_of(o, "arrivalAirport", "iataCode")
            a, b = request.stops.get(frm), request.stops.get(to)
            if a is None or b is None:
                continue  # a destination outside this search
            dep, arr = local(field_of(o, "departureDate"), a.tz), local(field_of(o, "arrivalDate"), b.tz)
            legs.append(Leg(
                operator=self.name, type="plane", direction=request.direction, from_city=a.city, to_city=b.city,
                from_hub=a.name, to_hub=b.name, from_code=frm, to_code=to, departure=dep, arrival=arr,
                duration_min=minutes(dep, arr), service=flight_number(o.get("flightNumber") or ""),
                price_eur=money(field_of(o, "price", "value")), price_kind=self.price_kind, converted=False,
                fee_eur=money(0), booking_url=booking_url(frm, to, dep.date().isoformat()), fetched_at=now,
            ))  # fmt: skip
        return legs
