import pytest

from cambista.chains.btc.keys import BitcoinKeys

PUBLISHED = {
    "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about": [
        "tb1q6rz28mcfaxtmd6v789l9rrlrusdprr9pqcpvkl",
        "tb1qd7spv5q28348xl4myc8zmh983w5jx32cjhkn97",
    ],
    "legal winner thank year wave sausage worth useful legal winner thank yellow": [
        "tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4",
        "tb1qdz087gr9rthdz0uu5pekjuc7ada86d95fmhdh0",
        "tb1qurg4y55dpv5z80yhgmjqq6gw83gujt5rg5zr3q",
    ],
}


@pytest.mark.parametrize("words", PUBLISHED, ids=lambda words: str(words).split()[0])
def test_the_addresses_are_the_ones_a_wallet_shows_for_the_same_seed(words: str) -> None:
    keys = BitcoinKeys("PAYOUT_SEED", f" {words.replace(' ', '  ')} ", "signet")

    assert [keys.address(index) for index in range(len(PUBLISHED[words]))] == PUBLISHED[words]


def test_the_keys_are_never_shown() -> None:
    [words, *_] = PUBLISHED

    assert "abandon" not in repr(BitcoinKeys("PAYOUT_SEED", words, "signet"))
