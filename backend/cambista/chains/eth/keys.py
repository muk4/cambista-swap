from functools import cache
from typing import TYPE_CHECKING

from eth_account import Account
from eth_account.hdaccount import key_from_seed, seed_from_mnemonic
from eth_utils.exceptions import ValidationError

if TYPE_CHECKING:
    from eth_account.signers.local import LocalAccount

PATH = "m/44'/60'/0'/0/{index}"


class EthereumKeys:
    def __init__(self, name: str, words: str) -> None:
        try:
            self._seed = seed_from_mnemonic(" ".join(words.split()), "")
        except ValidationError:
            message = f"{name} is not a valid seed phrase"
            raise ValueError(message) from None

        self.address = cache(self._address)

    def account(self, index: int) -> LocalAccount:
        return Account.from_key(key_from_seed(self._seed, PATH.format(index=index)))

    def _address(self, index: int) -> str:
        return self.account(index).address
