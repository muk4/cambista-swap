from dataclasses import replace
from typing import TYPE_CHECKING

from cambista.db.chain_state import read_down_networks
from cambista.db.commitments import read_commitments
from cambista.db.prices import read_prices
from cambista.domain.days import day_start
from cambista.domain.funds import Funds
from cambista.domain.quote import Quote, QuoteRequest, make_quote

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime
    from decimal import Decimal

    from cambista.db.database import Database
    from cambista.domain.offer import Offer
    from cambista.services.wallets import Wallets


class Quotes:
    def __init__(self, database: Database, offer: Offer, wallets: Wallets, clock: Callable[[], datetime]) -> None:
        self._database = database
        self._offer = offer
        self._wallets = wallets
        self._clock = clock

    async def quote(self, request: QuoteRequest, amount_at: Callable[[Mapping[str, Decimal]], Decimal] | None = None) -> Quote:
        wallet = await self._wallets.shown(request.payout_asset)

        async with self._database.connection() as connection:
            prices_usd = await read_prices(connection)

            if amount_at is not None:
                request = replace(request, amount=amount_at(prices_usd))

            commitments = await read_commitments(connection, request.payout_asset, day_start(self._clock()), wallet)
            down = request.first_of(await read_down_networks(connection))

        return replace(make_quote(self._offer, prices_usd, request, Funds(commitments, wallet)), down_network=down)
