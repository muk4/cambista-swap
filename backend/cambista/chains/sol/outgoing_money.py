import sys

STILL_OPEN = sys.maxsize


class OutgoingMoney:
    def __init__(self) -> None:
        self._last_slots: dict[str, int] = {}
        self._payments: dict[str, set[str]] = {}

    def expect(self, address: str, signature: str, last_slot: int = STILL_OPEN) -> None:
        self._last_slots[address] = last_slot
        self._payments.setdefault(address, set()).add(signature)

    def may_have_left(self, address: str, after_slot: int) -> bool:
        return after_slot < self._last_slots.get(address, STILL_OPEN)

    def has_payment(self, address: str, signature: str) -> bool:
        return signature in self._payments.get(address, ())

    def was_read(self, address: str) -> None:
        self._last_slots.setdefault(address, 0)
