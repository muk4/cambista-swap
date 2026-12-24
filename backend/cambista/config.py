from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from cambista.domain.amounts import AmountFormat
from cambista.domain.assets import Asset
from cambista.domain.fees import RateType
from cambista.domain.offer import Offer
from cambista.domain.payment_limits import PaymentLimits

if TYPE_CHECKING:
    from collections.abc import Mapping

RENDER_CLIENT_ADDRESS_HEADER = "CF-Connecting-IP"

MEMORY_WALLET_FUNDS = Decimal(100)

OFFER = Offer(
    assets=(Asset("ETH", 18, "Ethereum", "Ethereum Sepolia", 6), Asset("SOL", 9, "Solana", "Solana devnet", 1)),
    fees={RateType.FLOATING: Decimal("0.03"), RateType.FIXED: Decimal("0.04")},
    minimum_usd=Decimal(2),
    maximum_usd=Decimal(50),
    start_usd=Decimal(8),
    start_digits=2,
    limit_digits=4,
    amount_format=AmountFormat(whole_digits=20, fraction_digits=18),
    deposit_tolerance=Decimal("0.02"),
    wallet_share=Decimal("0.9"),
    daily_payout_usd=Decimal(500),
    active_swaps=20,
)


PAYMENT_LIMITS = PaymentLimits(retry_waits_seconds=(60, 600, 3600), confirm_seconds=3600, counted_silence_seconds=60, refusals=120)


@dataclass(frozen=True)
class EthereumConfig:
    provider_url: str = "https://eth-sepolia.g.alchemy.com/v2"
    chain_id: int = 11155111
    confirmations: int = OFFER.asset("ETH").confirmations
    call_seconds: float = 8
    fee_multiplier: Decimal = Decimal("2.5")
    most_gas: int = 300_000
    first_read_blocks: int = 100
    blocks_at_once: int = 5


MEMORY_NETWORK_FEES = {"ETH": Decimal("0.0001"), "SOL": Decimal("0.00001")}


@dataclass(frozen=True)
class Config:
    database_url: str = field(repr=False)
    frontend_origin: str = "http://localhost:4200"
    database_max_connections: int = 6
    database_connect_timeout_seconds: float = 2
    database_lock_timeout_seconds: float = 5
    database_statement_timeout_seconds: float = 15
    database_idle_in_transaction_timeout_seconds: float = 15
    database_command_timeout_seconds: float = 20
    health_timeout_seconds: float = 2.5
    migration_startup_wait_seconds: float = 10
    migration_retry_seconds: float = 5
    offer: Offer = OFFER
    payment_limits: PaymentLimits = PAYMENT_LIMITS
    price_url: str = "https://api.kraken.com"
    price_refresh_seconds: float = 60
    price_timeout_seconds: float = 10
    loop_restart_delay_seconds: float = 5
    loop_stop_grace_seconds: float = 10
    deposit_window_seconds: float = 7200
    network_loop_seconds: float = 5
    network_timeout_seconds: float = 10
    shown_balance_max_age_seconds: float = 60
    shown_balance_wait_seconds: float = 1
    settled_payout_margin_seconds: float = 600
    workers_start_delay_seconds: float = 0
    memory_networks: bool = False
    memory_block_seconds: float = 3
    contact_email: str = ""
    turnstile_url: str = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    turnstile_secret_key: str = field(default="", repr=False)
    bot_check_timeout_seconds: float = 5
    max_request_body_bytes: int = 4096
    request_limit: int = 120
    request_window_seconds: float = 60
    request_limit_max_addresses: int = 10_000
    request_limit_ipv6_prefix_bits: int = 64
    client_address_header: str = ""


def load_config(environment: Mapping[str, str]) -> Config:
    database_url = environment.get("DATABASE_URL")

    if not database_url:
        message = "DATABASE_URL is not set"
        raise ValueError(message)

    return Config(
        database_url=database_url,
        frontend_origin=environment.get("FRONTEND_ORIGIN") or Config.frontend_origin,
        workers_start_delay_seconds=int(environment.get("WORKERS_START_DELAY_SECONDS") or 0),
        memory_networks=environment.get("MEMORY_NETWORKS") == "true",
        contact_email=environment.get("CONTACT_EMAIL") or "",
        turnstile_secret_key=environment.get("TURNSTILE_SECRET_KEY") or "",
        client_address_header=RENDER_CLIENT_ADDRESS_HEADER if environment.get("RENDER") == "true" else "",
    )
