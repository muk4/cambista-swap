from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Self


class RequestAllowanceUsedError(Exception):
    pass


class RequestAllowance:
    def __init__(self, requests: int, whole: Self | None = None) -> None:
        self._left = requests
        self._whole = whole

    @property
    def is_used_up(self) -> bool:
        return self._left == 0 or (self._whole is not None and self._whole.is_used_up)

    def use_one(self) -> None:
        if self.is_used_up:
            raise RequestAllowanceUsedError

        self._left -= 1

        if self._whole is not None:
            self._whole.use_one()
