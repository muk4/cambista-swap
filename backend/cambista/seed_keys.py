from abc import ABC, abstractmethod
from functools import cache

from eth_account.hdaccount import seed_from_mnemonic
from eth_utils.exceptions import ValidationError


class SeedKeys(ABC):
    def __init__(self, name: str, words: str) -> None:
        try:
            self._seed = seed_from_mnemonic(" ".join(words.split()), "")
        except ValidationError:
            message = f"{name} is not a valid seed phrase"
            raise ValueError(message) from None

        self.address = cache(self._address)

    @abstractmethod
    def _address(self, index: int) -> str: ...
