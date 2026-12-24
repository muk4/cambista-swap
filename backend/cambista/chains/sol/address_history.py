from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection

    from cambista.chains.sol.history import Effect, Page, SolanaHistory
    from cambista.chains.sol.request_allowance import RequestAllowance


class AddressHistory:
    def __init__(self, history: SolanaHistory, address: str, payments: Collection[str], allowance: RequestAllowance) -> None:
        self.address = address
        self.payments = payments
        self._allowance = allowance
        self._history = history
        self._effects: dict[str, Effect] = {}

    async def page(self, since_slot: int, before: str | None = None) -> Page:
        self._allowance.use_one()

        return await self._history.page(self.address, since_slot, before)

    async def effect(self, signature: str) -> Effect:
        if signature not in self._effects:
            self._allowance.use_one()
            self._effects[signature] = await self._history.effect(self.address, signature)

        return self._effects[signature]
