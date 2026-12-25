from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, TypeAdapter

Hash = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Satoshi = Annotated[int, Field(ge=0, strict=True)]


class Status(BaseModel):
    is_confirmed: bool = Field(alias="confirmed", strict=True)
    height: int = Field(alias="block_height", default=0)


class Source(BaseModel):
    tx_hash: Hash = Field(alias="txid")
    output: int = Field(alias="vout")


class Output(BaseModel):
    address: str = Field(alias="scriptpubkey_address", default="")
    value: Satoshi


class Transaction(BaseModel):
    tx_hash: Hash = Field(alias="txid")
    sources: list[Source] = Field(alias="vin")
    outputs: list[Output] = Field(alias="vout")
    status: Status

    def paid_to(self, address: str) -> int:
        return sum(output.value for output in self.outputs if output.address == address)


class Unspent(BaseModel):
    tx_hash: Hash = Field(alias="txid")
    output: int = Field(alias="vout")
    status: Status
    value: Satoshi


class Spend(BaseModel):
    is_spent: bool = Field(alias="spent", strict=True)
    tx_hash: Hash | None = Field(alias="txid", default=None)
    status: Status | None = None


class Totals(BaseModel):
    received: Satoshi = Field(alias="funded_txo_sum")
    spent: Satoshi = Field(alias="spent_txo_sum")


class AddressTotals(BaseModel):
    confirmed: Totals = Field(alias="chain_stats")


class Block(BaseModel):
    height: int
    time: int = Field(alias="timestamp")


class Fees(BaseModel):
    fastest: Annotated[Decimal, Field(alias="fastestFee", ge=0)]


TRANSACTION = TypeAdapter(Transaction)
TRANSACTIONS = TypeAdapter(list[Transaction])
UNSPENT = TypeAdapter(list[Unspent])
SPEND = TypeAdapter(Spend)
SPENDS = TypeAdapter(list[Spend])
ADDRESS_TOTALS = TypeAdapter(AddressTotals)
BLOCK = TypeAdapter(Block)
FEES = TypeAdapter(Fees)
