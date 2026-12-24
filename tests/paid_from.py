from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping


class PaidFrom(dict[str, "Collection[str]"]):
    async def payments(self) -> Mapping[str, Collection[str]]:
        return self


def unpaid(*addresses: str) -> PaidFrom:
    return PaidFrom(dict.fromkeys(addresses, ()))
