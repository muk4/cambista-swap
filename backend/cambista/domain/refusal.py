from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


class InvalidInputError(Exception):
    def __init__(self, *, fields: tuple[str, ...], params: Mapping[str, str] | None = None) -> None:
        super().__init__(*fields)
        self.fields = fields
        self.params = dict(params or {})
