from typing import Annotated, Literal

from pydantic import AfterValidator, Base64Bytes, BaseModel, Field, TypeAdapter
from solders.hash import Hash, ParseHashError
from solders.signature import Signature


def readable_hash(text: str) -> str:
    try:
        return str(Hash.from_string(text))
    except ParseHashError:
        message = "This is not a hash"
        raise ValueError(message) from None


def readable_signature(text: str) -> str:
    return str(Signature.from_string(text))


class Context(BaseModel):
    slot: int


class Seen[Value](BaseModel):
    context: Context
    value: Value


class Account(BaseModel):
    lamports: int
    data: tuple[Base64Bytes, Literal["base64"]]


class Status(BaseModel):
    slot: int
    err: object
    level: str = Field(alias="confirmationStatus")


class Epoch(BaseModel):
    slot: int = Field(alias="absoluteSlot")
    block_height: int = Field(alias="blockHeight")


class HistoryRow(BaseModel):
    signature: str
    slot: int
    err: object


class Blockhash(BaseModel):
    blockhash: Annotated[str, AfterValidator(readable_hash)]
    last_valid_block_height: int = Field(alias="lastValidBlockHeight")


class RecentFee(BaseModel):
    unit_price: int = Field(alias="prioritizationFee")


class Simulation(BaseModel):
    err: object


class TransferContent(BaseModel):
    destination: str
    lamports: int


class ParsedTransfer(BaseModel):
    type: Literal["transfer"]
    info: TransferContent


class SystemTransfer(BaseModel):
    program: Literal["system"]
    parsed: ParsedTransfer


class OtherInstruction(BaseModel):
    pass


class AccountKey(BaseModel):
    pubkey: str


class Message(BaseModel):
    keys: list[AccountKey] = Field(alias="accountKeys")
    instructions: list[Annotated[SystemTransfer | OtherInstruction, Field(union_mode="left_to_right")]]


class Content(BaseModel):
    message: Message


class Meta(BaseModel):
    err: object
    balances_after: list[int] = Field(alias="postBalances")


class Transaction(BaseModel):
    meta: Meta
    transaction: Content


HASH = TypeAdapter(Annotated[str, AfterValidator(readable_hash)])
SIGNATURE = TypeAdapter(Annotated[str, AfterValidator(readable_signature)])
NUMBER = TypeAdapter(int)
BALANCE = TypeAdapter(Seen[int])
ACCOUNTS = TypeAdapter(Seen[list[Account | None]])
STATUSES = TypeAdapter(Seen[Annotated[list[Status | None], Field(min_length=1)]])
EPOCH = TypeAdapter(Epoch)
HISTORY = TypeAdapter(list[HistoryRow])
BLOCKHASH = TypeAdapter(Seen[Blockhash])
MESSAGE_FEE = TypeAdapter(Seen[int | None])
RECENT_FEES = TypeAdapter(list[RecentFee])
SIMULATION = TypeAdapter(Seen[Simulation])
TRANSACTION: TypeAdapter[Transaction | None] = TypeAdapter(Transaction | None)
