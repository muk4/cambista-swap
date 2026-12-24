from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from decimal import Decimal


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


class NoLiquidityError(Exception):
    def __init__(self, asset: str, maximum: Decimal | None) -> None:
        super().__init__(asset)
        self.asset = asset
        self.maximum = maximum


class SwapLimitError(Exception):
    pass


class FaucetLimitError(Exception):
    pass


class FaucetEmptyError(Exception):
    pass


class ExampleLimitError(Exception):
    pass


class SwapNotFoundError(Exception):
    pass
