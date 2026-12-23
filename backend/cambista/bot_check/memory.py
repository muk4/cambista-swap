class MemoryBotCheck:
    def __init__(self, good_token: str) -> None:
        self._good_token = good_token
        self.asked: list[str] = []

    async def passes(self, token: str) -> bool:
        self.asked.append(token)

        return token != "" and token == self._good_token
