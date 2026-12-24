from typing import override

from cambista.bot_check.base import BotCheck


class SkippedBotCheck(BotCheck):
    @override
    async def passes(self, token: str) -> bool:
        return True
