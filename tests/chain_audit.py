from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from solana_control import FINALIZED

from cambista.chains.eth.wei import from_wei
from cambista.chains.sol.lamports import from_lamports

if TYPE_CHECKING:
    from collections.abc import Collection

    from local_ethereum import LocalEthereum
    from local_solana import LocalSolana


@dataclass(frozen=True)
class Outflow:
    sender: str
    receiver: str
    amount: Decimal
    fee: Decimal = field(default=Decimal(0), compare=False)


def ethereum_outflows(network: LocalEthereum, senders: Collection[str]) -> dict[str, Outflow]:
    ours = {address.lower(): address for address in senders}
    head = int(network.anvil.ask("eth_blockNumber"), 16)
    mined_and_waiting = [*map(hex, range(head + 1)), "pending"]
    blocks = network.anvil.ask_all([("eth_getBlockByNumber", (number, True)) for number in mined_and_waiting])

    return {
        transaction["hash"]: Outflow(
            ours[transaction["from"]],
            transaction["to"],
            from_wei(int(transaction["value"], 16)),
            from_wei(int(transaction["gas"], 16) * int(transaction["maxFeePerGas"], 16)),
        )
        for block in blocks
        for transaction in block["transactions"]
        if transaction["from"] in ours
    }


def solana_outflows(network: LocalSolana, senders: Collection[str]) -> dict[str, Outflow]:
    outflows: dict[str, Outflow] = {}

    for sender in senders:
        rows = network.control.ask("getSignaturesForAddress", sender, FINALIZED)

        for signature in (row["signature"] for row in rows):
            content = network.control.transaction(signature)

            if _lost_money(content, sender):
                assert signature not in outflows, f"{signature} takes money from two of our addresses"
                outflows[signature] = _only_transfer(content, sender)

    return outflows


def _lost_money(content: dict[str, Any], address: str) -> bool:
    keys = [account["pubkey"] for account in content["transaction"]["message"]["accountKeys"]]
    position = keys.index(address)

    return content["meta"]["postBalances"][position] < content["meta"]["preBalances"][position]


def _only_transfer(content: dict[str, Any], sender: str) -> Outflow:
    instructions = content["transaction"]["message"]["instructions"]
    [sent] = [one["parsed"]["info"] for one in instructions if one.get("program") == "system"]
    assert (sent["source"], content["meta"]["err"]) == (sender, None)

    return Outflow(sender, sent["destination"], from_lamports(sent["lamports"]), from_lamports(content["meta"]["fee"]))
