from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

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


@pytest.mark.parametrize(("asset", "address_check"), [("ETH", is_eth_address), ("SOL", is_sol_address)])
def test_every_index_of_an_in_memory_network_has_its_own_address_that_no_wallet_would_accept(
    asset: str,
    address_check: Callable[[str], bool],
) -> None:
    network = MemoryNetwork(asset, address_check, 1, Decimal(0))
    addresses = [network.deposit_address(index) for index in range(3)]

    assert len(set(addresses)) == 3
    assert not any(is_eth_address(address) or is_sol_address(address) for address in addresses)
