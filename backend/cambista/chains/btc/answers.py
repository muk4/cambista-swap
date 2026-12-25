from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, Field, TypeAdapter, model_validator

Hash = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Whole = Annotated[int, Field(ge=0, strict=True)]


class Status(BaseModel):
    is_confirmed: bool = Field(alias="confirmed", strict=True)
    height: Whole = Field(alias="block_height", default=0)


class Source(BaseModel):
    tx_hash: Hash = Field(alias="txid")
    output: Whole = Field(alias="vout")


class Output(BaseModel):
    address: str = Field(alias="scriptpubkey_address", default="")
    value: Whole


class Transaction(BaseModel):
    tx_hash: Hash = Field(alias="txid")
    sources: list[Source] = Field(alias="vin")
    outputs: list[Output] = Field(alias="vout")
    status: Status

    def paid_to(self, address: str) -> int:
        return sum(output.value for output in self.outputs if output.address == address)


class Unspent(BaseModel):
    tx_hash: Hash = Field(alias="txid")
    output: Whole = Field(alias="vout")
    status: Status
    value: Whole


class Spend(BaseModel):
    is_spent: bool = Field(alias="spent", strict=True)
    tx_hash: Hash | None = Field(alias="txid", default=None)
    status: Status | None = None

    @model_validator(mode="after")
    def names_who_spent(self) -> Self:
        if self.is_spent != (self.tx_hash is not None and self.status is not None):
            message = "a spent output comes with what spent it, and only a spent one"
            raise ValueError(message)

        return self


class Totals(BaseModel):
    received: Whole = Field(alias="funded_txo_sum")
    spent: Whole = Field(alias="spent_txo_sum")

    @model_validator(mode="after")
    def spends_what_it_received(self) -> Self:
        if self.spent > self.received:
            message = "an address cannot spend more than it received"
            raise ValueError(message)

        return self


class AddressTotals(BaseModel):
    confirmed: Totals = Field(alias="chain_stats")


class Block(BaseModel):
    block_hash: Hash = Field(alias="id")
    height: Whole
    time: Whole = Field(alias="timestamp")


class Fees(BaseModel):
    fastest: Annotated[Decimal, Field(alias="fastestFee", ge=0)]


HASH = TypeAdapter(Hash)
TRANSACTION = TypeAdapter(Transaction)
TRANSACTIONS = TypeAdapter(list[Transaction])
UNSPENT = TypeAdapter(list[Unspent])
SPEND = TypeAdapter(Spend)
SPENDS = TypeAdapter(list[Spend])
ADDRESS_TOTALS = TypeAdapter(AddressTotals)
BLOCK = TypeAdapter(Block)
FEES = TypeAdapter(Fees)
