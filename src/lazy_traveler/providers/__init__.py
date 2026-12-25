"""Operator adapters. `ALL` lists one instance per operator; `execute` runs a request through the
operator's client and turns parse failures into FormatChanged on that operator."""

from lazy_traveler.providers.base import FormatChanged, Leg, Provider, Request
from lazy_traveler.providers.easyjet import EasyJet
from lazy_traveler.providers.flixbus import FlixBus
from lazy_traveler.providers.http import OperatorClient
from lazy_traveler.providers.ryanair import Ryanair
from lazy_traveler.providers.trenitalia import Trenitalia
from lazy_traveler.providers.wizzair import WizzAir


def all_providers() -> dict[str, Provider]:
    providers: list[Provider] = [Ryanair(), EasyJet(), WizzAir(), FlixBus(), Trenitalia()]
    return {p.name: p for p in providers}


async def execute(provider: Provider, client: OperatorClient, request: Request) -> list[Leg]:
    try:
        return await provider.run(client, request)
    except FormatChanged as e:
        if e.operator:  # already handled by the client
            raise
        raise client.parse_failed(e) from None
