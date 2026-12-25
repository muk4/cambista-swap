import uuid
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.db.chain_state import lock_chain_states, read_down_networks
from cambista.db.commitments import count_active_swaps, read_commitments
from cambista.db.deposits import read_main_deposit
from cambista.db.events import add_event, read_events
from cambista.db.payments import read_main_payment
from cambista.db.prices import read_prices
from cambista.db.swaps import insert_swap, next_deposit_index, read_swap
from cambista.domain.days import day_start
from cambista.domain.events import opening_events
from cambista.domain.fees import RateType
from cambista.domain.funds import Funds
from cambista.domain.payment import PaymentKind
from cambista.domain.quote import make_quote
from cambista.domain.refusal import BotCheckError, InvalidInputError, NoLiquidityError, ProviderDownError, SwapLimitError, SwapNotFoundError
from cambista.domain.swap import Swap, SwapStatus, estimated_payout

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping
    from datetime import datetime
    from decimal import Decimal

    from asyncpg.pool import PoolConnectionProxy

    from cambista.bot_check.base import BotCheck
    from cambista.config import Config
    from cambista.db.database import Database
    from cambista.domain.events import Event
    from cambista.domain.funds import Wallet
    from cambista.domain.quote import Quote, QuoteRequest
    from cambista.domain.swap import SwapRequest
    from cambista.services.wallets import Wallets


@dataclass(frozen=True)
class Confirmations:
    count: int
    required: int


@dataclass(frozen=True)
class Refund:
    received_amount: Decimal
    sent_amount: Decimal | None


@dataclass(frozen=True)
class SwapView:
    swap: Swap
    payout_amount: Decimal
    seconds_left: int
    received_amount: Decimal | None = None
    refund: Refund | None = None
    confirmations: Confirmations | None = None
    refund_until: datetime | None = None
    payment_tx_hash: str | None = None


class Swaps:
    def __init__(
        self,
        database: Database,
        config: Config,
        wallets: Wallets,
        bot_check: BotCheck,
        clock: Callable[[], datetime],
    ) -> None:
        self._database = database
        self._config = config
        self._wallets = wallets
        self._bot_check = bot_check
        self._clock = clock

    async def create(self, request: SwapRequest, bot_token: str) -> SwapView:
        async with self._database.connection() as connection:
            prices_usd = await read_prices(connection)
            down_networks = await read_down_networks(connection)

        self.check_offered(prices_usd, request.quote, down_networks)
        self._check_addresses(request)

        if not await self._bot_check.passes(bot_token):
            raise BotCheckError

        wallet = await self._wallets.ask(request.quote.payout_asset)

        async with self._database.connection() as connection, connection.transaction():
            await lock_chain_states(connection, request.quote.pair)

            return await self.place(connection, prices_usd, request, wallet)

    def check_offered(self, prices_usd: Mapping[str, Decimal], asked: QuoteRequest, down_networks: Collection[str]) -> None:
        make_quote(self._config.offer, prices_usd, asked)

        if (down := asked.first_of(down_networks)) is not None:
            raise ProviderDownError(down)

    async def place(self, connection: PoolConnectionProxy, prices_usd: Mapping[str, Decimal], request: SwapRequest, wallet: Wallet) -> SwapView:
        quote = await self._quote_within_limits(connection, prices_usd, request.quote, wallet)
        swap = await self._save(connection, request, quote)

        return SwapView(swap, quote.payout_amount, swap.seconds_left(self._clock()))

    async def read(self, swap_id: str) -> SwapView:
        async with self._database.connection() as connection, connection.transaction(isolation="repeatable_read", readonly=True):
            swap = await self._find(connection, swap_id)
            main_deposit = await read_main_deposit(connection, swap.id)
            payment = await read_main_payment(connection, swap.id)
            payout_amount = swap.payout_amount

            if payout_amount is None:
                payout_amount = estimated_payout(self._config.offer, await read_prices(connection), swap)

        now = self._clock()
        sent = None if payment is None else payment.confirmed_tx_hash
        view = SwapView(swap, payout_amount, swap.seconds_left(now), refund_until=swap.refund_until(now), payment_tx_hash=sent)

        if main_deposit is None or swap.status is SwapStatus.WAITING_DEPOSIT:
            return view

        received = main_deposit.deposit.amount

        if payment is not None and payment.kind is PaymentKind.PAYOUT:
            return replace(view, received_amount=received, confirmations=self._confirmations(payment.confirmations, swap.payout_asset))

        count, sent = (main_deposit.state.confirmations, None) if payment is None else (payment.confirmations, payment.sent_amount)
        refund = Refund(received, sent) if payment is not None or swap.status is SwapStatus.REFUNDING else None

        return replace(view, refund=refund, confirmations=self._confirmations(count, swap.deposit_asset))

    async def events(self, swap_id: str, after: int) -> list[Event]:
        async with self._database.connection() as connection:
            swap = await self._find(connection, swap_id)

            return await read_events(connection, swap.id, after)

    def _confirmations(self, count: int, asset: str) -> Confirmations:
        required = self._config.offer.asset(asset).confirmations

        return Confirmations(min(count, required), required)

    async def _find(self, connection: PoolConnectionProxy, swap_id: str) -> Swap:
        try:
            known = uuid.UUID(swap_id)
        except ValueError:
            raise SwapNotFoundError from None

        swap = await read_swap(connection, known)

        if swap is None:
            raise SwapNotFoundError

        return swap

    def _check_addresses(self, request: SwapRequest) -> None:
        deposit_network = self._wallets.network(request.quote.deposit_asset)
        payout_network = self._wallets.network(request.quote.payout_asset)
        checks = (
            ("payout_address", payout_network, request.payout_address),
            ("refund_address", deposit_network, request.refund_address),
        )
        wrong = tuple(field for field, network, address in checks if not network.is_valid_address(address))

        if wrong:
            raise InvalidInputError(fields=wrong)

    async def _quote_within_limits(
        self,
        connection: PoolConnectionProxy,
        prices_usd: Mapping[str, Decimal],
        asked: QuoteRequest,
        wallet: Wallet,
    ) -> Quote:
        if await count_active_swaps(connection, asked.deposit_asset) >= self._config.offer.active_swaps:
            raise SwapLimitError

        commitments = await read_commitments(connection, asked.payout_asset, day_start(self._clock()), wallet)
        quote = make_quote(self._config.offer, prices_usd, asked, Funds(commitments, wallet))

        if quote.shortage is not None:
            raise NoLiquidityError(quote.shortage.asset, quote.shortage.maximum)

        return quote

    async def _save(self, connection: PoolConnectionProxy, request: SwapRequest, quote: Quote) -> Swap:
        asked = request.quote
        is_fixed = asked.rate_type is RateType.FIXED
        now = self._clock()
        index = await next_deposit_index(connection)
        swap = Swap(
            id=uuid.uuid4(),
            deposit_asset=asked.deposit_asset,
            payout_asset=asked.payout_asset,
            rate_type=asked.rate_type,
            status=SwapStatus.WAITING_DEPOSIT,
            deposit_amount=quote.deposit_amount,
            payout_amount=quote.payout_amount if is_fixed else None,
            rate=quote.exact_rate if is_fixed else None,
            fee=quote.fee,
            payout_address=request.payout_address,
            refund_address=request.refund_address,
            deposit_index=index,
            deposit_address=self._wallets.network(asked.deposit_asset).deposit_address(index),
            expires_at=now + timedelta(seconds=self._config.deposit_window_seconds),
            is_example=request.is_example,
        )
        await insert_swap(connection, swap, quote.payout_amount, now)

        for event in opening_events(swap.deposit_asset):
            await add_event(connection, swap.id, event, now)

        return swap
