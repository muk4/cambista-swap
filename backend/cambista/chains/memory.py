from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


class MemoryNetwork:
    def __init__(self, asset: str, address_check: Callable[[str], bool]) -> None:
        self._asset = asset
        self._address_check = address_check

    def is_valid_address(self, address: str) -> bool:
        return self._address_check(address)

    def deposit_address(self, index: int) -> str:
        return f"memory-{self._asset.lower()}-{index}"
