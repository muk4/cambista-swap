import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Coroutine, Mapping


async def together(cases: Mapping[str, Coroutine[object, None, None]]) -> None:
    results = await asyncio.gather(*cases.values(), return_exceptions=True)
    failed = {name: result for name, result in zip(cases, results, strict=True) if result is not None}

    if failed:
        message = f"Failed: {'; '.join(failed)}"
        raise BaseExceptionGroup(message, list(failed.values()))
