import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING

from cambista.db.chain_state import lock_chain_state, read_down_networks
from cambista.db.commitments import read_commitments
from cambista.db.database import DATABASE_ERRORS
from cambista.db.faucet import count_claims, delete_claims_before, has_claim, insert_claim
from cambista.db.payments import insert_faucet_payment, read_signing
from cambista.db.prices import read_prices
from cambista.domain.days import day_start
from cambista.domain.faucet import Claim, faucet_amount, fits_daily_total
from cambista.domain.funds import free_funds
from cambista.domain.health import HealthCode
from cambista.domain.payment import PaymentStatus
from cambista.domain.refusal import BotCheckError, FaucetEmptyError, FaucetLimitError, InvalidInputError, ProviderDownError
from cambista.services.network_context import may_pass_by_itself

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping
    from datetime import datetime
    from decimal import Decimal

    from asyncpg.pool import PoolConnectionProxy

    from cambista.bot_check.base import BotCheck
    from cambista.config import Config
    from cambista.db.database import Database
    from cambista.domain.assets import Asset
    from cambista.domain.funds import Wallet
    from cambista.services.wallets import Wallets

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Grant:
    asset: str
    amount: Decimal
    tx_hash: str | None


@dataclass(eq=False)
class Faucet:
    database: Database
    config: Config
    wallets: Wallets
    bot_check: BotCheck
    clock: Callable[[], datetime]
    note: Callable[[str], Awaitable[None]]

    async def amounts(self) -> dict[str, Decimal]:
        async with self.database.connection() as connection:
            prices_usd = await read_prices(connection)

        return {asset.code: self._amount(asset, prices_usd) for asset in self.config.offer.assets}

    async def claim(self, claim: Claim, bot_token: str) -> Grant:
        answer_by = asyncio.get_running_loop().time() + self.config.faucet.answer_wait_seconds
        asset = self.config.offer.find(claim.asset)

        if asset is None:
            raise InvalidInputError(fields=("asset",))

        async with self.database.connection() as connection:
            if asset.code in await read_down_networks(connection):
                raise ProviderDownError(asset.code)

        if not self.wallets.network(asset.code).is_valid_address(claim.address):
            raise InvalidInputError(fields=("address",))

        if not await self.bot_check.passes(bot_token):
            raise BotCheckError

        wallet_address = asset.same_address(claim.address)
        await self.forget_old_claims()

        async with self.database.connection() as connection:
            if await has_claim(connection, claim.ip, wallet_address):
                raise FaucetLimitError

            await self._keep_within_daily_total(connection, asset)

        payment_id, amount = await self._save(asset, claim, await self.wallets.ask(asset.code))

        return Grant(asset.code, amount, await self._signed_tx(payment_id, answer_by))

    async def forget_old_claims(self) -> None:
        async with self.database.connection() as connection:
            await delete_claims_before(connection, self.clock() - timedelta(seconds=self.config.faucet.claim_window_seconds))

    def _amount(self, asset: Asset, prices_usd: Mapping[str, Decimal]) -> Decimal:
        digits = self.config.offer.limit_digits

        return faucet_amount(self.config.faucet.usd, prices_usd[asset.code], digits=digits, decimals=asset.decimals)

    async def _keep_within_daily_total(self, connection: PoolConnectionProxy, asset: Asset) -> None:
        if not fits_daily_total(await count_claims(connection, asset.code), self.config.faucet):
            raise FaucetEmptyError

    async def _save(self, asset: Asset, claim: Claim, wallet: Wallet) -> tuple[int, Decimal]:
        async with self.database.connection() as connection, connection.transaction():
            await lock_chain_state(connection, asset.code)
            await self._keep_within_daily_total(connection, asset)
            now = self.clock()
            amount = self._amount(asset, await read_prices(connection))
            commitments = await read_commitments(connection, asset.code, day_start(now), wallet)

            if free_funds(self.config.offer, commitments, wallet) < amount:
                raise FaucetEmptyError

            payment_id = await insert_faucet_payment(connection, asset.code, claim.address, amount)

            if not await insert_claim(connection, replace(claim, address=asset.same_address(claim.address)), payment_id, now):
                raise FaucetLimitError

        return payment_id, amount

    async def _signed_tx(self, payment_id: int, answer_by: float) -> str | None:
        try:
            while True:
                async with self.database.connection() as connection:
                    signing = await read_signing(connection, payment_id)

                if signing.status is not PaymentStatus.QUEUED or asyncio.get_running_loop().time() >= answer_by:
                    return signing.tx_hash

                await asyncio.sleep(self.config.faucet.check_seconds)
        except DATABASE_ERRORS as error:
            logger.warning("The claim is saved, but its transaction could not be looked up: %r", error)

            if not may_pass_by_itself(error):
                await self.note(HealthCode.UNHANDLED_ERROR)

            return None
