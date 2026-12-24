import uuid
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.db.deposits import read_main_deposit
from cambista.db.events import add_event, read_events
from cambista.db.payments import read_main_payment
from cambista.db.prices import read_prices
from cambista.db.swaps import insert_swap, next_deposit_index, read_swap
from cambista.domain.events import opening_events
from cambista.domain.fees import RateType
from cambista.domain.payment import PaymentKind
from cambista.domain.quote import make_quote
from cambista.domain.refusal import BotCheckError, InvalidInputError, ProviderDownError, SwapNotFoundError
from cambista.domain.swap import Swap, SwapStatus, estimated_payout

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime
    from decimal import Decimal

    from asyncpg.pool import PoolConnectionProxy

    from cambista.bot_check.base import BotCheck
    from cambista.chains.base import ChainAdapter
    from cambista.config import Config
    from cambista.db.database import Database
    from cambista.domain.events import Event
    from cambista.domain.quote import Quote
    from cambista.domain.swap import SwapRequest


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


class Swaps:
    def __init__(
        self,
        database: Database,
        config: Config,
        networks: Mapping[str, ChainAdapter],
        bot_check: BotCheck,
        clock: Callable[[], datetime],
    ) -> None:
        self._database = database
        self._config = config
        self._networks = networks
        self._bot_check = bot_check
        self._clock = clock

    async def create(self, request: SwapRequest, bot_token: str) -> SwapView:
        async with self._database.connection() as connection:
            prices_usd = await read_prices(connection)

        quote = make_quote(self._config.offer, prices_usd, request.quote)
        deposit_network = self._network(request.quote.deposit_asset)
        self._check_addresses(request, deposit_network, self._network(request.quote.payout_asset))

        if not await self._bot_check.passes(bot_token):
            raise BotCheckError

        swap = await self._save(request, quote, deposit_network)

        return SwapView(swap, quote.payout_amount, swap.seconds_left(self._clock()))

    async def read(self, swap_id: str) -> SwapView:
        async with self._database.connection() as connection, connection.transaction(isolation="repeatable_read", readonly=True):
            swap = await self._find(connection, swap_id)
            main_deposit = await read_main_deposit(connection, swap.id)
            payment = await read_main_payment(connection, swap.id)
            payout_amount = swap.payout_amount

            if payout_amount is None:
                payout_amount = estimated_payout(self._config.offer, await read_prices(connection), swap)

        refund_until = swap.watch_until if swap.status is SwapStatus.EXPIRED else None
        view = SwapView(swap, payout_amount, swap.seconds_left(self._clock()), refund_until=refund_until)

        if main_deposit is None or swap.status is SwapStatus.WAITING_DEPOSIT:
            return view

        received = main_deposit.deposit.amount

        if payment is None:
            confirmations = self._confirmations(main_deposit.state.confirmations, swap.deposit_asset)
            refund = Refund(received, None) if swap.status is SwapStatus.REFUNDING else None

            return replace(view, refund=refund, confirmations=confirmations)

        if payment.kind is PaymentKind.REFUND:
            confirmations = self._confirmations(payment.confirmations, swap.deposit_asset)

            return replace(view, refund=Refund(received, payment.sent_amount), confirmations=confirmations)

        return replace(view, received_amount=received, confirmations=self._confirmations(payment.confirmations, swap.payout_asset))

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

    def _network(self, asset: str) -> ChainAdapter:
        network = self._networks.get(asset)

        if network is None:
            raise ProviderDownError(asset)

        return network

    def _check_addresses(self, request: SwapRequest, deposit_network: ChainAdapter, payout_network: ChainAdapter) -> None:
        checks = (
            ("payout_address", payout_network, request.payout_address),
            ("refund_address", deposit_network, request.refund_address),
        )
        wrong = tuple(field for field, network, address in checks if not network.is_valid_address(address))

        if wrong:
            raise InvalidInputError(fields=wrong)

    async def _save(self, request: SwapRequest, quote: Quote, deposit_network: ChainAdapter) -> Swap:
        asked = request.quote
        is_fixed = asked.rate_type is RateType.FIXED
        now = self._clock()

        async with self._database.connection() as connection, connection.transaction():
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
                deposit_address=deposit_network.deposit_address(index),
                expires_at=now + timedelta(seconds=self._config.deposit_window_seconds),
            )
            await insert_swap(connection, swap)

            for event in opening_events(swap.deposit_asset):
                await add_event(connection, swap.id, event, now)

        return swap
