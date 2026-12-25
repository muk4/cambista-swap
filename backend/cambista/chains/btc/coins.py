import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cambista.chains.base import ProviderUnavailableError, RejectedError, TryLaterError
from cambista.chains.btc.answers import SPENDS, UNSPENT
from cambista.chains.btc.provider import RefusedRequestError, TooLongAnswerError
from cambista.chains.btc.satoshi import from_satoshi, to_satoshi
from cambista.chains.btc.saved_data import Outpoint, Spent
from cambista.chains.btc.signer import Coin

if TYPE_CHECKING:
    from collections.abc import Iterable

    from cambista.chains.base import Transfer
    from cambista.chains.btc.provider import BitcoinProvider
    from cambista.config import BitcoinConfig


@dataclass(frozen=True)
class Purse:
    coins: list[Coin]
    is_whole: bool
    hidden: int = 0
    why_hidden: str = ""

    def may_hold_more_than(self, satoshi: int) -> bool:
        return not self.is_whole or (self.hidden > 0 and _worth(self.coins) + self.hidden > satoshi)


def _worth(coins: Iterable[Coin]) -> int:
    return sum(coin.satoshi for coin in coins)


def _spent_by(payouts: Iterable[Spent]) -> set[Outpoint]:
    return {coin for payout in payouts for coin in payout.coins}


class Coins:
    def __init__(self, provider: BitcoinProvider, config: BitcoinConfig) -> None:
        self._provider = provider
        self._config = config

    async def to_take(self, transfer: Transfer, address: str) -> list[Coin]:
        wanted = to_satoshi(transfer.amount)
        taken = [] if transfer.deposit is None else await self._paid_by(transfer.deposit, address)
        left = wanted - _worth(taken)

        if left > 0:
            confirmed, _ = await self._unspent(address)

            for coin in sorted(confirmed, key=lambda coin: (coin.height, coin.place)):
                if transfer.deposit != coin.place.tx_hash and coin.satoshi <= left:
                    taken.append(coin)
                    left -= coin.satoshi

        if left != 0:
            message = f"The coins at {address} do not add up to {transfer.amount} BTC, {from_satoshi(left)} is left"
            raise RejectedError(message)

        return taken

    async def to_pay_with(self, transfer: Transfer, address: str) -> Purse:
        recent = [Spent.read(chain_data) for chain_data in transfer.recent]
        last = None if transfer.after is None else Spent.read(transfer.after)

        try:
            confirmed, waiting = await self._unspent(address)
        except (RefusedRequestError, TooLongAnswerError) as error:
            known = list({spent.tx_hash: spent for spent in (*([] if last is None else [last]), *recent)}.values())

            return await self._change_of(known, transfer, address, str(error))

        spent = _spent_by(recent)

        if last is not None and {*last.coins} <= {coin.place for coin in confirmed}:
            spent |= {*last.coins}

        free = [coin for coin in confirmed if coin.place not in spent]
        why_hidden = (
            f"The provider is behind: it does not know the payouts that spent the coins of {address}"
            if len(free) < len(confirmed)
            else f"The coins of {address} that can pay {transfer.amount} BTC wait for a block"
        )
        hidden = _worth(confirmed) - _worth(free) + _worth(waiting)

        return Purse(self._in_order(free), is_whole=True, hidden=hidden, why_hidden=why_hidden)

    async def _change_of(self, payouts: list[Spent], transfer: Transfer, address: str, refusal: str) -> Purse:
        spent = _spent_by(payouts)
        change: list[Coin] = []

        for payout in payouts[: self._config.known_payouts]:
            with contextlib.suppress(RejectedError, TryLaterError):
                change += [coin for coin in await self._paid_by(payout.tx_hash, address) if coin.place not in spent]

            if self._is_enough(change, transfer):
                break

        return Purse(self._in_order(change), is_whole=False, why_hidden=refusal)

    def _is_enough(self, coins: list[Coin], transfer: Transfer) -> bool:
        most_vbytes = self._config.usual_vbytes + len(coins) * self._config.input_vbytes

        return _worth(coins) > to_satoshi(transfer.amount) + most_vbytes * self._config.highest_fee_rate

    def _in_order(self, coins: list[Coin]) -> list[Coin]:
        return sorted(coins, key=lambda coin: (-coin.satoshi, coin.height, coin.place))

    async def _unspent(self, address: str) -> tuple[list[Coin], list[Coin]]:
        confirmed: list[Coin] = []
        waiting: list[Coin] = []

        for unspent in await self._provider.ask(UNSPENT, f"/address/{address}/utxo"):
            coin = Coin(Outpoint(unspent.tx_hash, unspent.output), unspent.value, unspent.status.height)
            (confirmed if unspent.status.is_confirmed else waiting).append(coin)

        return confirmed, waiting

    async def _paid_by(self, tx_hash: str, address: str) -> list[Coin]:
        paying = await self._provider.transaction(tx_hash)

        if paying is None:
            message = f"The network does not know {tx_hash}, which paid {address}"
            raise RejectedError(message)

        if not paying.status.is_confirmed:
            message = f"{tx_hash}, which paid {address}, waits for a block again"
            raise TryLaterError(message)

        spends = await self._provider.ask(SPENDS, f"/tx/{tx_hash}/outspends")

        if len(spends) != len(paying.outputs):
            message = f"The provider told about {len(spends)} of the {len(paying.outputs)} outputs of {tx_hash}"
            raise ProviderUnavailableError(message)

        paid = [(index, output) for index, output in enumerate(paying.outputs) if output.address == address]

        spent = [spends[index].tx_hash for index, _ in paid if spends[index].is_spent]

        if spent:
            message = f"What {tx_hash} paid {address} is already spent by {spent[0]}"
            raise RejectedError(message)

        return [Coin(Outpoint(tx_hash, index), output.value, paying.status.height) for index, output in paid]
