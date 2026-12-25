import os
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

from dying_network import Death, DyingNetwork
from local_ethereum import DEPOSIT_SEED, PAYOUT_SEED
from local_solana import ShiftedKeys
from serving import PRICES
from swapping import GOOD_TOKEN

from cambista.bot_check.memory import MemoryBotCheck
from cambista.chains.eth.keys import EthereumKeys
from cambista.chains.eth.network import EthereumNetwork
from cambista.chains.eth.provider import EthereumProvider
from cambista.chains.eth_address import is_eth_address
from cambista.chains.sol.network import SolanaNetwork
from cambista.chains.sol.provider import SolanaProvider
from cambista.chains.sol_address import is_sol_address
from cambista.config import DEPOSIT_LIMITS, ETHEREUM, SOLANA, Config
from cambista.main import Outside, create_app
from cambista.prices.memory import MemoryPrices

if TYPE_CHECKING:
    from fastapi import FastAPI

WATCH_SECONDS = 6


def ethereum() -> EthereumNetwork:
    provider = EthereumProvider(os.environ["ANVIL_URL"], ETHEREUM.call_seconds)
    payout_keys, deposit_keys = EthereumKeys("PAYOUT_SEED", PAYOUT_SEED), EthereumKeys("DEPOSIT_SEED", DEPOSIT_SEED)

    settings = replace(ETHEREUM, fee_multiplier=Decimal(1))

    return EthereumNetwork(provider, payout_keys, deposit_keys, is_eth_address, settings)


def solana() -> SolanaNetwork:
    settings = replace(SOLANA, genesis_hash=os.environ["SOLANA_GENESIS_HASH"])
    provider = SolanaProvider(os.environ["SOLANA_URL"], settings.call_seconds)
    shift = int(os.environ["SOLANA_KEY_SHIFT"])
    payout_keys = ShiftedKeys("PAYOUT_SEED", PAYOUT_SEED, shift)
    deposit_keys = ShiftedKeys("DEPOSIT_SEED", DEPOSIT_SEED, shift)

    return SolanaNetwork(provider, payout_keys, deposit_keys, is_sol_address, settings)


def create() -> FastAPI:
    death = Death(os.environ["DIES_AT"], int(os.environ["DIES_AFTER"]))
    config = Config(
        database_url=os.environ["DATABASE_URL"],
        network_loop_seconds=0.1,
        price_refresh_seconds=1,
        watch_window_seconds=WATCH_SECONDS,
        deposit_limits=replace(DEPOSIT_LIMITS, watch_margin_seconds=1),
        request_limit=1_000_000,
    )
    networks = {"ETH": DyingNetwork(ethereum(), death), "SOL": DyingNetwork(solana(), death)}

    return create_app(config, Outside(MemoryPrices(PRICES), MemoryBotCheck(GOOD_TOKEN), networks))
