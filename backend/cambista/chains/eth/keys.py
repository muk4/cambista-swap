from typing import TYPE_CHECKING, override

from eth_account import Account
from eth_account.hdaccount import key_from_seed

from cambista.seed_keys import SeedKeys

if TYPE_CHECKING:
    from eth_account.signers.local import LocalAccount

PATH = "m/44'/60'/0'/0/{index}"


class EthereumKeys(SeedKeys):
    def account(self, index: int) -> LocalAccount:
        return Account.from_key(key_from_seed(self._seed, PATH.format(index=index)))

    @override
    def _address(self, index: int) -> str:
        return self.account(index).address
