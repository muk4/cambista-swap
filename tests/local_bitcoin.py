import secrets
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING, override

from bitcoin_control import BitcoinControl
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED
from mempool_stand_in import StandIn

from cambista.chains.base import TEST_WALLET_INDEX, RejectedError
from cambista.chains.btc.keys import BitcoinKeys
from cambista.chains.btc.network import BitcoinNetwork
from cambista.chains.btc.provider import BitcoinProvider
from cambista.chains.btc.satoshi import from_satoshi
from cambista.chains.btc.saved_data import Outpoint
from cambista.chains.btc.signer import Coin, Payment
from cambista.chains.btc_address import is_btc_address
from cambista.config import BITCOIN, BitcoinConfig

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping

    from bdkpython import Descriptor
    from controlled_network import ControlledNetwork

    from cambista.chains.base import SignedTx, Transfer, TxState

SHIFTS = 1_000_000
INDEXES_FOR_ONE_TEST = 1000
WALLET_FUNDS = Decimal(1)
REFUND_VBYTES = 110
AT_ONCE = replace(
    BITCOIN,
    network="regtest",
    first_pause_seconds=0,
    longest_pause_seconds=0,
    patience_seconds=0,
    tip_seconds=0,
    reread_seconds=0,
    reads_at_once=1000,
    kept_seconds=0,
    answer_seconds=0,
    doubted_answer_seconds=0,
    lost_answer_seconds=0,
)


class ShiftedBitcoinKeys(BitcoinKeys):
    def __init__(self, name: str, words: str, shift: int) -> None:
        super().__init__(name, words, "regtest")
        self._shift = shift

    @override
    def descriptor(self, index: int) -> Descriptor:
        return super().descriptor(self._shift + index)


class LocalBitcoin(BitcoinNetwork):
    def __init__(self, stand_in: StandIn, settings: BitcoinConfig) -> None:
        shift = secrets.randbelow(SHIFTS) * INDEXES_FOR_ONE_TEST
        self.stand_in = stand_in
        self.node = stand_in.node
        self.settings = replace(settings, provider_url=stand_in.url, genesis_hash=self.node.ask("getblockhash", 0))
        self.payout_keys = ShiftedBitcoinKeys("PAYOUT_SEED", PAYOUT_SEED, shift)
        self.deposit_keys = ShiftedBitcoinKeys("DEPOSIT_SEED", DEPOSIT_SEED, shift)
        self.provider = BitcoinProvider(self.settings)
        super().__init__(self.provider, self.settings, self.payout_keys, self.deposit_keys, partial(is_btc_address, network="regtest"))
        self.forced_states: dict[str, TxState] = {}
        self.refused_addresses: set[str] = set()
        self.fundings: set[str] = set()

    @property
    def fee(self) -> Decimal:
        rate = Decimal(str(self.stand_in.fastest_fee)) * self.settings.fee_multiplier

        return from_satoshi(int(min(max(rate, self.settings.lowest_fee_rate), self.settings.highest_fee_rate) * REFUND_VBYTES))

    @fee.setter
    def fee(self, fee: Decimal) -> None:
        self.stand_in.fastest_fee = float(fee * 100_000_000 / REFUND_VBYTES / self.settings.fee_multiplier)

    def _set_balance(self, keys: BitcoinKeys, index: int, funds: Decimal) -> None:
        address = keys.address(index)

        if self.held(address) > funds:
            self.empty(keys, index)

        if (missing := funds - self.held(address)) > 0:
            self.fundings.add(self.node.pay({address: missing}))
            self.mine()

    @property
    def test_funds(self) -> Decimal:
        return self.held(self.deposit_keys.address(TEST_WALLET_INDEX))

    @test_funds.setter
    def test_funds(self, funds: Decimal) -> None:
        self._set_balance(self.deposit_keys, TEST_WALLET_INDEX, funds)

    @property
    def funds(self) -> Decimal:
        return self.held(self.payout_address())

    @funds.setter
    def funds(self, funds: Decimal) -> None:
        self._set_balance(self.payout_keys, 0, funds)

    def empty(self, keys: BitcoinKeys, index: int) -> None:
        coins = [Coin(Outpoint(tx_hash, output), value) for (tx_hash, output), (_, value) in self.stand_in.now().unspent(keys.address(index)).items()]
        away = self._signer.sign(keys.descriptor(index), coins, Payment(self.node.ask("getnewaddress"), None), self.settings.lowest_fee_rate)
        self.node.ask("sendrawtransaction", away.raw_tx.hex())
        self.mine()

    @override
    async def sign(self, transfer: Transfer) -> SignedTx:
        if transfer.to_address in self.refused_addresses:
            message = f"{transfer.to_address} does not accept transfers"
            raise RejectedError(message)

        return await super().sign(transfer)

    @override
    async def _state_of(self, tx_hash: str) -> TxState:
        return self.forced_states.get(tx_hash) or await super()._state_of(tx_hash)

    def pay(self, address: str, amount: Decimal) -> str:
        return self.node.pay({address: amount})

    def mine(self, blocks: int = 1) -> None:
        for _ in range(blocks):
            self.node.mine_without(self.stand_in.hidden)

    def forget(self, tx_hash: str) -> None:
        self.stand_in.hidden.add(tx_hash)
        self.reorganise(tx_hash)

    def reorganise(self, tx_hash: str) -> None:
        found = self.node.find(tx_hash)

        if found.block is not None:
            blocks = self.node.height() - found.block[0] + 1
            self.node.drop_blocks_from(found.block[0])
            self.node.mine_empty(blocks)

    def bring_back(self, tx_hash: str) -> None:
        self.stand_in.hidden.remove(tx_hash)

    def fall_behind(self) -> None:
        self.stand_in.freeze()

    def catch_up(self) -> None:
        self.stand_in.frozen = None

    def held(self, address: str) -> Decimal:
        return from_satoshi(sum(value for _, value in self.stand_in.now().unspent(address).values()))

    def unspent(self, address: str) -> set[str]:
        return {tx_hash for tx_hash, _ in self.stand_in.now().unspent(address)}

    def received(self, address: str) -> dict[str, Decimal]:
        view = self.stand_in.now()
        coins = view.coins(address)
        paid: dict[str, int] = {}

        for (tx_hash, _), (transaction, value) in coins.items():
            if tx_hash not in self.fundings and not any(coin in coins for coin in transaction.spends):
                paid[tx_hash] = paid.get(tx_hash, 0) + value

        return {tx_hash: from_satoshi(value) for tx_hash, value in paid.items()}


def bitcoin_of(networks: Mapping[str, ControlledNetwork]) -> LocalBitcoin:
    network = networks["BTC"]
    assert isinstance(network, LocalBitcoin)

    return network


@asynccontextmanager
async def local_bitcoin(url: str, settings: BitcoinConfig = AT_ONCE) -> AsyncGenerator[LocalBitcoin]:
    node = BitcoinControl(url)
    node.mine_everything(2)
    stand_in = StandIn(node, node.height())
    await stand_in.start()
    network = LocalBitcoin(stand_in, settings)

    try:
        network.funds = WALLET_FUNDS
        network.test_funds = WALLET_FUNDS

        yield network
    finally:
        await network.close()
        await stand_in.stop()
        node.close()
