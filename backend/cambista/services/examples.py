from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from cambista.chains.base import TEST_WALLET_INDEX, RejectedError, Transfer, answer_within
from cambista.db.chain_state import lock_chain_states, read_down_networks
from cambista.db.examples import count_examples, read_open_deposits
from cambista.db.payments import insert_example_deposit
from cambista.db.prices import read_prices
from cambista.db.swaps import read_unused_deposit_index
from cambista.domain.days import day_start
from cambista.domain.example import OpenDeposits, covers, example_amount
from cambista.domain.quote import QuoteRequest
from cambista.domain.refusal import BotCheckError, ExampleLimitError, ProviderDownError
from cambista.domain.service_wallet import ServiceWallet
from cambista.domain.swap import SwapRequest
from cambista.services.network_context import NO_ANSWER

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from asyncpg.pool import PoolConnectionProxy

    from cambista.bot_check.base import BotCheck
    from cambista.config import Config
    from cambista.db.database import Database
    from cambista.domain.fees import RateType
    from cambista.domain.quote import Quote
    from cambista.services.quotes import Quotes
    from cambista.services.swaps import Swaps, SwapView
    from cambista.services.wallets import Wallets

NOTHING_WAITING = OpenDeposits(amount=Decimal(0), count=0)


@dataclass(frozen=True)
class ExampleOffer:
    deposit_asset: str
    payout_asset: str
    usd: Decimal
    quote: Quote
    payout_address: str
    refund_address: str


@dataclass(eq=False)
class Examples:
    database: Database
    config: Config
    wallets: Wallets
    bot_check: BotCheck
    clock: Callable[[], datetime]
    swaps: Swaps
    quotes: Quotes

    async def offer(self, rate_type: RateType) -> ExampleOffer:
        limits = self.config.example
        asked = QuoteRequest(limits.deposit_asset, limits.payout_asset, rate_type, None)
        quote = await self.quotes.quote(asked, lambda prices_usd: example_amount(self.config.offer, limits, prices_usd))

        return ExampleOffer(limits.deposit_asset, limits.payout_asset, limits.usd, quote, *self._test_addresses())

    async def create(self, rate_type: RateType, bot_token: str) -> SwapView:
        limits = self.config.example

        async with self.database.connection() as connection:
            prices_usd = await read_prices(connection)
            amount = example_amount(self.config.offer, limits, prices_usd)
            asked = QuoteRequest(limits.deposit_asset, limits.payout_asset, rate_type, amount)
            down_networks = await read_down_networks(connection)

        self.swaps.check_offered(prices_usd, asked, down_networks)
        request = SwapRequest(asked, *self._test_addresses(), is_example=True)

        if not await self.bot_check.passes(bot_token):
            raise BotCheckError

        async with self.database.connection() as connection:
            await self._check_the_day(connection)
            unused_index = await read_unused_deposit_index(connection)

        test_wallet = await self.wallets.ask_test(limits.deposit_asset)

        if not covers(test_wallet.balance, NOTHING_WAITING, amount, fee=Decimal(0)):
            raise ExampleLimitError

        fee = await self._fee(limits.deposit_asset, unused_index, amount)
        wallet = await self.wallets.ask(limits.payout_asset)

        async with self.database.connection() as connection, connection.transaction():
            await lock_chain_states(connection, asked.pair)
            await self._check_the_day(connection)
            waiting = await read_open_deposits(connection, limits.deposit_asset, test_wallet.settled_before)

            if not covers(test_wallet.balance, waiting, amount, fee):
                raise ExampleLimitError

            view = await self.swaps.place(connection, prices_usd, request, wallet)
            await insert_example_deposit(connection, view.swap)

        return view

    async def _check_the_day(self, connection: PoolConnectionProxy) -> None:
        if await count_examples(connection, day_start(self.clock())) >= self.config.example.daily:
            raise ExampleLimitError

    async def _fee(self, asset: str, index: int, amount: Decimal) -> Decimal:
        network = self.wallets.network(asset)
        transfer = Transfer(TEST_WALLET_INDEX, network.deposit_address(index), amount)

        try:
            return await answer_within(self.config.network_timeout_seconds, network.transfer_fee(transfer))
        except RejectedError as error:
            raise ExampleLimitError from error
        except NO_ANSWER as error:
            raise ProviderDownError(asset) from error

    def _test_addresses(self) -> tuple[str, str]:
        limits = self.config.example
        assets = (limits.payout_asset, limits.deposit_asset)
        payout_address, refund_address = (self.wallets.address(ServiceWallet(asset, is_test=True)) for asset in assets)

        return payout_address, refund_address
