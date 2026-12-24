from itertools import count
from typing import Any

import httpx


class JsonRpc:
    def __init__(self, url: str) -> None:
        self.url = url
        self._client = httpx.Client(base_url=url)
        self._ids = count()

    def ask(self, method: str, *question: object) -> Any:  # noqa: ANN401 - the answer of a local network can be anything
        return self.ask_all([(method, question)])[0]

    def ask_all(self, questions: list[tuple[str, tuple[object, ...]]]) -> list[Any]:
        if not questions:
            return []

        asked = [{"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": question} for method, question in questions]
        answers = {answer["id"]: answer for answer in self._client.post("/", json=asked).raise_for_status().json()}

        for answer in answers.values():
            assert "error" not in answer, answer["error"]

        return [answers[question["id"]]["result"] for question in asked]

    def close(self) -> None:
        self._client.close()
