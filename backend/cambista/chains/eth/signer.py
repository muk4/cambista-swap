from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING

from eth_utils.address import to_checksum_address

from cambista.chains.base import ProviderUnavailableError, RejectedError, SignedTx, TryLaterError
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


@dataclass(frozen=True)
class Trial:
    sender: str
    to_address: str
    value: int
    block: int


class EthereumSigner:
    def __init__(self, provider: EthereumProvider, config: EthereumConfig) -> None:
        self._provider = provider
        self._config = config

    async def raised_gas_price(self) -> int:
        return int(Decimal(await self._provider.number("eth_gasPrice")) * self._config.fee_multiplier)

    async def gas(self, trial: Trial, own_address: str) -> int:
        try:
            gas = await self._estimate(trial)
        except ProviderRefusalError as error:
            message = f"{trial.to_address} cannot take the transfer: {error}"
            raise RejectedError(message) from None
        except TryLaterError:
            raise
        except ProviderUnavailableError:
            gas = await self._estimate_unless_receiver_fails(trial, own_address)

        if gas > self._config.most_gas:
            message = f"A transfer to {trial.to_address} takes {gas} gas, more than {self._config.most_gas}"
            raise RejectedError(message)

        return gas

    async def _estimate(self, trial: Trial) -> int:
        call = {"from": trial.sender, "to": trial.to_address, "value": hex(trial.value)}
        answer = self._provider.ask("eth_estimateGas", call, hex(trial.block))

        return quantity(await self._provider.in_time(answer, self._config.estimate_seconds))

    async def _estimate_unless_receiver_fails(self, trial: Trial, own_address: str) -> int:
        try:
            await self._estimate(replace(trial, to_address=own_address))
        except ProviderRefusalError as error:
            raise ProviderUnavailableError(str(error)) from None

        try:
            return await self._estimate(trial)
        except TryLaterError:
            raise
        except (ProviderRefusalError, ProviderUnavailableError) as error:
            message = f"{trial.to_address} cannot take the transfer, although {own_address} can: {error}"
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
