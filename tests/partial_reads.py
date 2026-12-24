from typing import TYPE_CHECKING

from cambista.chains.memory import MemoryNetwork

if TYPE_CHECKING:
    from stage import Stage


def limit_reads(stage: Stage, blocks: int | None) -> None:
    network = stage.networks["ETH"]
    assert isinstance(network, MemoryNetwork)
    network.read_limit = blocks
