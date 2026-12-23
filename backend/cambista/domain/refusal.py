from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


class InvalidInputError(Exception):
    def __init__(self, *, fields: tuple[str, ...], params: Mapping[str, str] | None = None) -> None:
        super().__init__(*fields)
        self.fields = fields
        self.params = dict(params or {})


class BotCheckError(Exception):
    pass


class ProviderDownError(Exception):
    def __init__(self, asset: str) -> None:
        super().__init__(asset)
        self.asset = asset


class SwapNotFoundError(Exception):
    pass
