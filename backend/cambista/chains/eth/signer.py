from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from eth_utils.address import to_checksum_address

from cambista.chains.base import ProviderUnavailableError, RejectedError, SignedTx
from cambista.chains.eth.provider import ProviderRefusalError, quantity
from cambista.chains.eth.wei import from_wei

if TYPE_CHECKING:
    from eth_account.signers.local import LocalAccount

    from cambista.chains.eth.provider import EthereumProvider
    from cambista.config import EthereumConfig


@dataclass(frozen=True)
class Fee:
    gas: int
    gas_price: int

    @property
    def wei(self) -> int:
        return self.gas * self.gas_price


@dataclass(frozen=True)
class Payment:
    nonce: int
    to_address: str
    value: int
    fee: Fee


class EthereumSigner:
    def __init__(self, provider: EthereumProvider, config: EthereumConfig) -> None:
        self._provider = provider
        self._config = config

    async def raised_gas_price(self) -> int:
        return int(Decimal(await self._provider.number("eth_gasPrice")) * self._config.fee_multiplier)

    async def gas(self, sender: str, to_address: str, value: int, own_address: str) -> int:
        try:
            gas = await self._estimate(sender, to_address, value)
        except ProviderRefusalError as error:
            message = f"{to_address} cannot take the transfer: {error}"
            raise RejectedError(message) from None
        except ProviderUnavailableError:
            gas = await self._estimate_unless_receiver_fails(sender, to_address, value, own_address)

        if gas > self._config.most_gas:
            message = f"A transfer to {to_address} takes {gas} gas, more than {self._config.most_gas}"
            raise RejectedError(message)

        return gas

    async def _estimate(self, sender: str, to_address: str, value: int) -> int:
        call = {"from": sender, "to": to_address, "value": hex(value)}

        return quantity(await self._provider.in_time(self._provider.ask("eth_estimateGas", call), self._config.estimate_seconds))

    async def _estimate_unless_receiver_fails(self, sender: str, to_address: str, value: int, own_address: str) -> int:
        try:
            await self._estimate(sender, own_address, value)
        except ProviderRefusalError as error:
            raise ProviderUnavailableError(str(error)) from None

        try:
            return await self._estimate(sender, to_address, value)
        except (ProviderRefusalError, ProviderUnavailableError) as error:
            message = f"{to_address} cannot take the transfer, although {own_address} can: {error}"
            raise RejectedError(message) from None

    def sign(self, account: LocalAccount, payment: Payment) -> SignedTx:
        signed = account.sign_transaction(
            {
                "type": 2,
                "chainId": self._config.chain_id,
                "nonce": payment.nonce,
                "to": to_checksum_address(payment.to_address),
                "value": payment.value,
                "gas": payment.fee.gas,
                "maxFeePerGas": payment.fee.gas_price,
                "maxPriorityFeePerGas": payment.fee.gas_price,
            }
        )
        chain_data = {"from": account.address, "nonce": str(payment.nonce)}

        return SignedTx(signed.hash.to_0x_hex(), bytes(signed.raw_transaction), chain_data, from_wei(payment.value))
