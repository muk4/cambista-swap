import time
from base64 import b64encode
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

SOMEBODY = "somebody"


@dataclass(frozen=True)
class Movement:
    signature: str
    slot: int
    received: int
    balance: int
    program: str
    err: object


class ScriptedLedger:
    def __init__(self, slot: int) -> None:
        self.slot = slot
        self.unreadable: dict[str, object] = {}
        self._movements: dict[str, list[Movement]] = {}
        self._where: dict[str, tuple[str, int]] = {}

    @property
    def answers(self) -> dict[str, object]:
        return {
            "getSlot": self._newest_slot,
            "getMultipleAccounts": self.accounts,
            "getSignaturesForAddress": self._page,
            "getTransaction": self._transaction,
        }

    def balance(self, address: str) -> int:
        movements = self._movements.get(address)

        return movements[-1].balance if movements else 0

    def move(self, address: str, lamports: int, slot: int | None = None, program: str = "system", err: object = None) -> str:
        self.slot = slot or self.slot + 1
        movements = self._movements.setdefault(address, [])
        signature = f"{address}-{len(movements)}"
        balance = self.balance(address) + (lamports if err is None else 0)
        self._where[signature] = (address, len(movements))
        movements.append(Movement(signature, self.slot, max(lamports, 0), balance, program, err))

        return signature

    def flood(self, address: str, transfers: int, lamports: int = 1, slots: int = 1) -> list[str]:
        first = self.slot + 1

        return [self.move(address, lamports, first + number * slots // transfers) for number in range(transfers)]

    def accounts(self, asked: Sequence[str], _: object) -> dict[str, Any]:
        now = int(time.time()).to_bytes(8, "little", signed=True)
        accounts = [{"lamports": self.balance(address), "data": ["", "base64"]} for address in asked[1:]]

        return {"context": {"slot": self.slot}, "value": [{"lamports": 1, "data": [b64encode(now).decode(), "base64"]}, *accounts]}

    def _newest_slot(self, _: object) -> int:
        return self.slot

    def _page(self, address: str, question: Mapping[str, int | str]) -> object:
        if address in self.unreadable:
            return self.unreadable[address]

        movements = self._movements.get(address, [])
        before = question.get("before")
        end = len(movements) if before is None else self._where[str(before)][1]
        start = max(0, end - int(question["limit"]))

        return [{"signature": moved.signature, "slot": moved.slot, "err": moved.err} for moved in reversed(movements[start:end])]

    def _transaction(self, signature: str, _: object) -> object:
        address, place = self._where[signature]
        moved = self._movements[address][place]
        info = {"source": SOMEBODY, "destination": address, "lamports": moved.received}
        instruction = {"program": moved.program, "parsed": {"type": "transfer", "info": info}}
        message = {"accountKeys": [{"pubkey": SOMEBODY}, {"pubkey": address}], "instructions": [instruction]}

        return {"meta": {"err": moved.err, "postBalances": [1, moved.balance]}, "transaction": {"message": message}}
