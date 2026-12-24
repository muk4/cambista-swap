from typing import TYPE_CHECKING

from cambista.chains.sol.deposit_reader import DepositReader
from cambista.chains.sol.history import SolanaHistory
from cambista.chains.sol.outgoing_money import OutgoingMoney

if TYPE_CHECKING:
    from cambista.chains.sol.provider import SolanaProvider
    from cambista.config import SolanaConfig


def started_reader(asked: SolanaProvider, config: SolanaConfig, outgoing: OutgoingMoney | None = None) -> DepositReader:
    return DepositReader(asked, SolanaHistory(asked, config.signatures_at_once), outgoing or OutgoingMoney(), config)
