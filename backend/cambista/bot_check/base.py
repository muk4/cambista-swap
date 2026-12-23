from typing import Protocol


class BotCheck(Protocol):
    async def passes(self, token: str) -> bool: ...
