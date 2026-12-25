from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import TYPE_CHECKING

from cambista.domain.amounts import AmountFormat
from cambista.domain.assets import Asset
from cambista.domain.collection import CollectionLimits
from cambista.domain.deposit_limits import DepositLimits
from cambista.domain.example import ExampleLimits
from cambista.domain.faucet import FaucetLimits
from cambista.domain.fees import RateType
from cambista.domain.offer import Offer
from cambista.domain.payment_limits import PaymentLimits

if TYPE_CHECKING:
    from collections.abc import Mapping

RENDER_CLIENT_ADDRESS_HEADER = "CF-Connecting-IP"

MEMORY_WALLET_FUNDS = Decimal(100)

IS_BITCOIN_ON = False

OFFER = Offer(
    assets=(
        Asset("ETH", 18, "Ethereum", "Ethereum Sepolia", 6, "https://sepolia.etherscan.io/{path}", ignores_address_case=True),
        Asset("SOL", 9, "Solana", "Solana devnet", 1, "https://explorer.solana.com/{path}?cluster=devnet"),
        Asset("BTC", 8, "Bitcoin", "Bitcoin signet", 1, "https://mempool.space/signet/{path}", prefixes_ignoring_case=("tb1",)),
    ),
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
    switched_off=() if IS_BITCOIN_ON else ("BTC",),
)

DEPOSIT_LIMITS = DepositLimits(
    confirm_seconds=86400,
    counted_silence_seconds=60,
    gone_seconds=60,
    lost_check_seconds=3600,
    further_deposits=10,
    watch_margin_seconds=300,
    unread_alarm_seconds=600,
    unread_seconds=21_600,
    unread_break_seconds=300,
)

PAYMENT_LIMITS = PaymentLimits(
    retry_waits_seconds=(60, 600, 3600), confirm_seconds=3600, counted_silence_seconds=60, refusals=120, unanswered_seconds=600, recent_payouts=20
)

SLOW_CONFIRM_SECONDS = {"BTC": 10_800}

COLLECTION_LIMITS = CollectionLimits(tries=3, retry_seconds=86400, given_up_check_seconds=600)

FAUCET_LIMITS = FaucetLimits(
    assets=("ETH", "SOL", "BTC"),
    usd=Decimal(10),
    daily_usd=Decimal(100),
    claim_window_seconds=86400,
    answer_wait_seconds=8,
    check_seconds=0.5,
    forget_seconds=600,
)

EXAMPLE_LIMITS = ExampleLimits(deposit_asset="ETH", payout_asset="SOL", usd=Decimal(2), daily=50)


@dataclass(frozen=True)
class EthereumConfig:
    provider_url: str = "https://eth-sepolia.g.alchemy.com/v2"
    chain_id: int = 11155111
    confirmations: int = OFFER.asset("ETH").confirmations
    call_seconds: float = 8
    estimate_seconds: float = 2
    fee_multiplier: Decimal = Decimal("2.5")
    replacement_multiplier: Decimal = Decimal("1.25")
    most_gas: int = 300_000
    first_read_blocks: int = 100
    newest_block_seconds: float = 120
    blocks_at_once: int = 5
    single_receipts: int = 3


@dataclass(frozen=True)
class SolanaConfig:
    provider_url: str = "https://solana-devnet.g.alchemy.com/v2"
    genesis_hash: str = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG"
    call_seconds: float = 8
    fee_multiplier: Decimal = Decimal("2.5")
    compute_units: int = 1000
    expiry_margin_blocks: int = 100
    check_seconds: float = 2
    first_read_slots: int = 6000
    full_read_slots: int = 18_000
    newest_slot_seconds: float = 120
    idle_seconds: float = 60
    accounts_at_once: int = 100
    histories_at_once: int = 5
    signatures_at_once: int = 1000
    transactions_one_by_one: int = 5
    small_transfers: int = 11
    large_transfer: Decimal = Decimal("0.001")
    deposits_for_address: int = 20
    address_seconds: float = 4
    requests_for_address: int = 10
    requests_for_read: int = 25


@dataclass(frozen=True)
class BitcoinConfig:
    provider_url: str = "https://mempool.space/signet/api"
    network: str = "signet"
    genesis_hash: str = "00000008819873e925422c1ff0f99f7cc9bbb232af63a077a480a3633bee1ef6"
    call_seconds: float = 8
    first_pause_seconds: float = 5
    longest_pause_seconds: float = 120
    patience_seconds: float = 90
    tip_seconds: float = 60
    newest_block_seconds: float = 10_800
    reread_seconds: float = 120
    reads_at_once: int = 2
    kept_seconds: float = 300
    answer_seconds: float = 20
    doubt_seconds: float = 120
    doubted_answer_seconds: float = 3
    lost_answer_seconds: float = 60
    listen_seconds: float = 1
    ping_seconds: float = 30
    reconnect_seconds: float = 15
    tracked_addresses: int = 1000
    most_answer_bytes: int = 4_000_000
    fee_multiplier: Decimal = Decimal("2.5")
    lowest_fee_rate: Decimal = Decimal(2)
    highest_fee_rate: Decimal = Decimal(50)
    replacement_multiplier: Decimal = Decimal("1.25")
    replacement_step: Decimal = Decimal(1)
    known_payouts: int = 3
    input_vbytes: int = 68
    usual_vbytes: int = 141
    most_inputs: int = 50


ETHEREUM = EthereumConfig()

SOLANA = SolanaConfig()

BITCOIN = BitcoinConfig()

KEY_VARIABLES = ("ALCHEMY_API_KEY", "PAYOUT_SEED", "DEPOSIT_SEED")

MEMORY_NETWORK_FEES = {"ETH": Decimal("0.0001"), "SOL": Decimal("0.00001"), "BTC": Decimal("0.00001")}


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
    health_save_seconds: float = 1
    migration_startup_wait_seconds: float = 10
    migration_retry_seconds: float = 5
    offer: Offer = OFFER
    deposit_limits: DepositLimits = DEPOSIT_LIMITS
    payment_limits: PaymentLimits = PAYMENT_LIMITS
    slow_confirm_seconds: Mapping[str, float] = field(default_factory=lambda: SLOW_CONFIRM_SECONDS)
    collection_limits: CollectionLimits = COLLECTION_LIMITS
    faucet: FaucetLimits = FAUCET_LIMITS
    example: ExampleLimits = EXAMPLE_LIMITS
    price_url: str = "https://api.kraken.com"
    price_refresh_seconds: float = 60
    price_timeout_seconds: float = 10
    loop_restart_delay_seconds: float = 5
    loop_stop_grace_seconds: float = 10
    deposit_window_seconds: float = 7200
    watch_window_seconds: float = 21600
    network_loop_seconds: float = 5
    network_timeout_seconds: float = 10
    outage_seconds: float = 60
    shown_balance_max_age_seconds: float = 60
    shown_balance_wait_seconds: float = 1
    settled_payout_margin_seconds: float = 600
    workers_start_delay_seconds: float = 0
    memory_networks: bool = False
    memory_block_seconds: float = 3
    low_balance_usd: Decimal = Decimal(100)
    test_wallets: tuple[str, ...] = ("ETH",)
    health_window_seconds: float = 3600
    health_event_resolution_seconds: float = 10
    health_balance_max_age_seconds: float = 300
    unreadable_balance_seconds: float = 900
    loop_silence_seconds: float = 300
    stale_prices_seconds: float = 3600
    contact_email: str = ""
    is_bot_check_on: bool = False
    turnstile_url: str = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    turnstile_secret_key: str = field(default="", repr=False)
    ethereum: EthereumConfig = ETHEREUM
    solana: SolanaConfig = SOLANA
    bitcoin: BitcoinConfig = BITCOIN
    alchemy_api_key: str = field(default="", repr=False)
    payout_seed: str = field(default="", repr=False)
    deposit_seed: str = field(default="", repr=False)
    bot_check_timeout_seconds: float = 5
    max_request_body_bytes: int = 4096
    request_limit: int = 120
    request_window_seconds: float = 60
    request_limit_max_addresses: int = 10_000
    request_limit_ipv6_prefix_bits: int = 64
    client_address_header: str = ""

    def payment_limits_of(self, asset: str) -> PaymentLimits:
        return replace(self.payment_limits, confirm_seconds=self.slow_confirm_seconds.get(asset, self.payment_limits.confirm_seconds))


def required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name)

    if not value:
        message = f"{name} is not set"
        raise ValueError(message)

    return value


def check_networks(environment: Mapping[str, str]) -> None:
    missing = [name for name in KEY_VARIABLES if not environment.get(name)]

    if 0 < len(missing) < len(KEY_VARIABLES):
        message = f"Without {' and '.join(missing)} no network can be turned on, set all of {', '.join(KEY_VARIABLES)} or none"
        raise ValueError(message)

    if not missing and environment["PAYOUT_SEED"].split() == environment["DEPOSIT_SEED"].split():
        message = "PAYOUT_SEED and DEPOSIT_SEED must be two different seeds"
        raise ValueError(message)

    if environment.get("MEMORY_NETWORKS") == "true" and environment.get("RENDER") == "true":
        message = "MEMORY_NETWORKS is only for local runs, so it cannot be turned on on Render"
        raise ValueError(message)


def load_config(environment: Mapping[str, str]) -> Config:
    database_url = required(environment, "DATABASE_URL")
    check_networks(environment)

    return Config(
        database_url=database_url,
        frontend_origin=environment.get("FRONTEND_ORIGIN") or Config.frontend_origin,
        workers_start_delay_seconds=int(environment.get("WORKERS_START_DELAY_SECONDS") or 0),
        memory_networks=environment.get("MEMORY_NETWORKS") == "true",
        contact_email=environment.get("CONTACT_EMAIL") or "",
        turnstile_secret_key=environment.get("TURNSTILE_SECRET_KEY") or "",
        alchemy_api_key=environment.get("ALCHEMY_API_KEY") or "",
        payout_seed=environment.get("PAYOUT_SEED") or "",
        deposit_seed=environment.get("DEPOSIT_SEED") or "",
        client_address_header=RENDER_CLIENT_ADDRESS_HEADER if environment.get("RENDER") == "true" else "",
    )
