from typing import Protocol


class ChainAdapter(Protocol):
    def is_valid_address(self, address: str) -> bool: ...

    def deposit_address(self, index: int) -> str: ...
