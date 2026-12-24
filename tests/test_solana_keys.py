import pytest

from cambista.chains.sol.keys import SolanaKeys

PUBLISHED = {
    "pill tomorrow foster begin walnut borrow virtual kick shift mutual shoe scatter": [
        "5F86TNSTre3CYwZd1wELsGQGhqG2HkN3d8zxhbyBSnzm",
        "AWjbG5SH5VEay5ksZbGHHgJhYRhM1rsN5Z538cfFvs4a",
        "TdFkuCzMB6ikLWbhxXkHT8ZZFdqD7LrD5QbuRYQCp18",
    ],
    "test test test test test test test test test test test junk": [
        "oeYf6KAJkLYhBuR8CiGc6L4D4Xtfepr85fuDgA9kq96",
        "AqynRZwvVqUPRwRJXvm6odUb3t93fDjnWe3p6BeuUFxD",
        "CqMbRgMuEhQi9BUS8xP44Wk5nENm48FqJnfjEi4eNb1k",
    ],
    "legal winner thank year wave sausage worth useful legal winner thank yellow": [
        "BLeUXTx9thHGT7VJUtF9vHEmfMDgW1nnKZ9UVer2CoLX",
        "EdjcxP8MmXP4yRHguEVoH75kbXVfZNFXPgNfL9NqcXXK",
        "AFG4eoTGSCdNemYFQhhJBqT7tJwo3WdC4Raeq9SkXx7p",
    ],
}


@pytest.mark.parametrize("words", PUBLISHED, ids=lambda words: str(words).split()[0])
def test_the_addresses_are_the_ones_phantom_shows_for_the_same_seed(words: str) -> None:
    keys = SolanaKeys("PAYOUT_SEED", words)

    assert [keys.address(index) for index in range(3)] == PUBLISHED[words]
    assert [str(keys.keypair(index).pubkey()) for index in range(3)] == PUBLISHED[words]
