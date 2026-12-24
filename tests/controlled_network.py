from typing import TYPE_CHECKING, Protocol

from cambista.chains.base import ChainAdapter

if TYPE_CHECKING:
    from decimal import Decimal

    from cambista.chains.base import TxState


class ControlledNetwork(ChainAdapter, Protocol):
    forced_states: dict[str, TxState]
    refused_addresses: set[str]

    @property
    def fee(self) -> Decimal: ...

    @fee.setter
    def fee(self, fee: Decimal) -> None: ...

    @property
    def funds(self) -> Decimal: ...

    @funds.setter
    def funds(self, funds: Decimal) -> None: ...

    @property
    def test_funds(self) -> Decimal: ...

    @test_funds.setter
    def test_funds(self, funds: Decimal) -> None: ...

    def pay(self, address: str, amount: Decimal) -> str: ...

    def mine(self, blocks: int = 1) -> None: ...

    def forget(self, tx_hash: str) -> None: ...

    def bring_back(self, tx_hash: str) -> None: ...

    def fall_behind(self) -> None: ...

    def catch_up(self) -> None: ...

    def received(self, address: str) -> dict[str, Decimal]: ...

    def held(self, address: str) -> Decimal: ...
