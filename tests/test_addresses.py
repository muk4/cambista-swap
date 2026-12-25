from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from cambista.chains.btc_address import is_btc_address
from cambista.chains.eth_address import is_eth_address
from cambista.chains.memory import MemoryNetwork
from cambista.chains.sol_address import is_sol_address

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.mark.parametrize(
    "address",
    [
        "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed",
        "0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d359",
        "0xde709f2102306220921060314715629080e2fb77",
        "0x52908400098527886E0F7030069857D2E4169EE7",
    ],
)
def test_an_ethereum_address_is_accepted(address: str) -> None:
    assert is_eth_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "0x5AAeb6053F3E94C9b9A09f33669435E7Ef1BeAed",
        "0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d35",
        "0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d3599",
        "fB6916095ca1df60bB79Ce92cE3Ea74c37c5d359",
        "0XDE709F2102306220921060314715629080E2FB77",
        "0xge709f2102306220921060314715629080e2fb77",
        " 0xde709f2102306220921060314715629080e2fb77",
        "0xde709f2102306220921060314715629080e2fb77\n",
        "So11111111111111111111111111111111111111112",
        "",
    ],
)
def test_anything_else_is_not_an_ethereum_address(address: str) -> None:
    assert not is_eth_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "11111111111111111111111111111111",
        "So11111111111111111111111111111111111111112",
        "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
    ],
)
def test_a_solana_address_is_accepted(address: str) -> None:
    assert is_sol_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "1111111111111111111111111111111",
        "111111111111111111111111111111111",
        "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5D",
        "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DAx",
        "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ50A",
        "0xde709f2102306220921060314715629080e2fb77",
        "z" * 44,
        "z" * 100_000,
        " So11111111111111111111111111111111111111112",
        "So11111111111111111111111111111111111111112\n",
        "\ud800",
        "",
    ],
)
def test_anything_else_is_not_a_solana_address(address: str) -> None:
    assert not is_sol_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "tb1qr43szfcs3u074u0hhmh9ndnd6eua4acjn8x35t",
        "tb1q3n37w8hcvdwjhunezwaksrtl3zksyw8297vauk",
        "tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4",
        "TB1QJGX204HXFWUSE548JC34FJZG6FFQ8PVRQWLEX4",
        "tb1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vq47zagq",
        "mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn",
        "2MzQwSSnBHWHqSAqtTVQ6v47XtaisrJa1Vc",
    ],
)
def test_a_bitcoin_test_address_is_accepted(address: str) -> None:
    assert is_btc_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq",
        "BC1QAR0SRRR7XFKVY5L643LYDNW9RE59GTZZWF5MDQ",
        "bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr",
        "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",
        "3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy",
        "bcrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kygt080",
        "tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex5",
        "Tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4",
        " tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4",
        "tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4\n",
        "bitcoin:tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4",
        "0xde709f2102306220921060314715629080e2fb77",
        "So11111111111111111111111111111111111111112",
        "\ud800",
        "z" * 100_000,
        "",
    ],
)
def test_a_mainnet_address_and_anything_else_is_not_a_bitcoin_test_address(address: str) -> None:
    assert not is_btc_address(address)


@pytest.mark.parametrize(("asset", "address_check"), [("ETH", is_eth_address), ("SOL", is_sol_address), ("BTC", is_btc_address)])
def test_every_index_of_an_in_memory_network_has_its_own_address_that_no_wallet_would_accept(
    asset: str,
    address_check: Callable[[str], bool],
) -> None:
    network = MemoryNetwork(asset, address_check, 1, Decimal(0))
    addresses = [network.deposit_address(index) for index in range(3)]

    assert len(set(addresses)) == 3
    assert not any(check(address) for check in (is_eth_address, is_sol_address, is_btc_address) for address in addresses)
