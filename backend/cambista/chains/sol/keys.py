from typing import override

from solders.keypair import Keypair

from cambista.seed_keys import SeedKeys

PATH = "m/44'/501'/{index}'/0'"


class SolanaKeys(SeedKeys):
    def keypair(self, index: int) -> Keypair:
        return Keypair.from_seed_and_derivation_path(self._seed, PATH.format(index=index))

    @override
    def _address(self, index: int) -> str:
        return str(self.keypair(index).pubkey())
