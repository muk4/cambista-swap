from cambista.db.database import Database
from cambista.db.prices import read_prices
from cambista.domain.offer import Offer
from cambista.domain.quote import Quote, QuoteRequest, make_quote


class Quotes:
    def __init__(self, database: Database, offer: Offer) -> None:
        self._database = database
        self._offer = offer

    async def quote(self, request: QuoteRequest) -> Quote:
        async with self._database.connection() as connection:
            prices_usd = await read_prices(connection)

        return make_quote(self._offer, prices_usd, request)
