from typing import override

from bdkpython import DerivationPath, Descriptor, DescriptorSecretKey, Mnemonic, Network, NetworkKind

from cambista.seed_keys import SeedKeys

PATH = "m/84'/1'/0'/0/{index}"


class BitcoinKeys(SeedKeys):
    def __init__(self, name: str, words: str, network: str) -> None:
        super().__init__(name, words)
        self.network = Network[network.upper()]
        self._root = DescriptorSecretKey(NetworkKind.TEST, Mnemonic.from_string(" ".join(words.split())), None)

    def descriptor(self, index: int) -> Descriptor:
        key = self._root.derive(DerivationPath(PATH.format(index=index)))

        return Descriptor(f"wpkh({key})", NetworkKind.TEST)

    @override
    def _address(self, index: int) -> str:
        return str(self.descriptor(index).derive_address(0, self.network))
