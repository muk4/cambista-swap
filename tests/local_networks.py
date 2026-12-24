from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from typing import TYPE_CHECKING

from local_ethereum import anvil, local_ethereum
from local_solana import local_solana

from cambista.main import memory_networks

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Generator, Mapping
    from contextlib import AbstractAsyncContextManager

    from controlled_network import ControlledNetwork

type LocalNetworks = Mapping[str, Callable[[], AbstractAsyncContextManager[ControlledNetwork]]]


@contextmanager
def local_networks(validator_url: str) -> Generator[LocalNetworks]:
    with anvil() as anvil_url:
        yield {"ETH": lambda: local_ethereum(anvil_url), "SOL": lambda: local_solana(validator_url)}


@asynccontextmanager
async def started(local: LocalNetworks) -> AsyncGenerator[dict[str, ControlledNetwork]]:
    networks: dict[str, ControlledNetwork] = {**memory_networks()}

    async with AsyncExitStack() as stack:
        for asset, start in local.items():
            networks[asset] = await stack.enter_async_context(start())

        yield networks
