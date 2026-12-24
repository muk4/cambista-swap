from enum import StrEnum
from typing import TYPE_CHECKING, NoReturn

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from cambista.domain.amounts import plain
from cambista.domain.refusal import (
    BotCheckError,
    ExampleLimitError,
    FaucetEmptyError,
    FaucetLimitError,
    InvalidInputError,
    NoLiquidityError,
    ProviderDownError,
    SwapLimitError,
    SwapNotFoundError,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping


class ErrorCode(StrEnum):
    VALIDATION = "VALIDATION"
    BOT_CHECK = "BOT_CHECK"
    PROVIDER_DOWN = "PROVIDER_DOWN"
    NO_LIQUIDITY = "NO_LIQUIDITY"
    SWAP_LIMIT = "SWAP_LIMIT"
    NOT_FOUND = "NOT_FOUND"
    RATE_LIMITED = "RATE_LIMITED"
    FAUCET_LIMIT = "FAUCET_LIMIT"
    FAUCET_EMPTY = "FAUCET_EMPTY"
    EXAMPLE_LIMIT = "EXAMPLE_LIMIT"


STATUSES = {
    ErrorCode.VALIDATION: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.BOT_CHECK: status.HTTP_403_FORBIDDEN,
    ErrorCode.PROVIDER_DOWN: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.NO_LIQUIDITY: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.SWAP_LIMIT: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.RATE_LIMITED: status.HTTP_429_TOO_MANY_REQUESTS,
    ErrorCode.FAUCET_LIMIT: status.HTTP_429_TOO_MANY_REQUESTS,
    ErrorCode.FAUCET_EMPTY: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.EXAMPLE_LIMIT: status.HTTP_429_TOO_MANY_REQUESTS,
}


PLAIN_REFUSALS: dict[type[Exception], ErrorCode] = {
    BotCheckError: ErrorCode.BOT_CHECK,
    SwapLimitError: ErrorCode.SWAP_LIMIT,
    SwapNotFoundError: ErrorCode.NOT_FOUND,
    FaucetLimitError: ErrorCode.FAUCET_LIMIT,
    FaucetEmptyError: ErrorCode.FAUCET_EMPTY,
    ExampleLimitError: ErrorCode.EXAMPLE_LIMIT,
}


class ErrorBody(BaseModel):
    code: ErrorCode
    fields: list[str]
    params: dict[str, str]


def error_responses(*codes: ErrorCode) -> dict[int | str, dict[str, type[ErrorBody]]]:
    return {STATUSES[code]: {"model": ErrorBody} for code in codes}


def refusal_response(code: ErrorCode, fields: list[str] | None = None, params: Mapping[str, str] | None = None) -> JSONResponse:
    body = ErrorBody(code=code, fields=fields or [], params=dict(params or {}))

    return JSONResponse(body.model_dump(mode="json"), status_code=STATUSES[code])


def _refusal(error: Exception) -> tuple[ErrorCode, list[str], Mapping[str, str]]:
    fields: list[str] = []
    params: Mapping[str, str] = {}

    match error:
        case InvalidInputError():
            code, fields, params = ErrorCode.VALIDATION, list(error.fields), error.params
        case RequestValidationError():
            names = [[part for part in detail["loc"] if isinstance(part, str)][-1] for detail in error.errors()]
            code, fields = ErrorCode.VALIDATION, list(dict.fromkeys(names))
        case ProviderDownError():
            code, params = ErrorCode.PROVIDER_DOWN, {"asset": error.asset}
        case NoLiquidityError():
            most = {} if error.maximum is None else {"maximum": plain(error.maximum)}
            code, params = ErrorCode.NO_LIQUIDITY, {"asset": error.asset, **most}
        case _ if type(error) in PLAIN_REFUSALS:
            code = PLAIN_REFUSALS[type(error)]
        case _:
            raise error

    return code, fields, params


async def _raise_past_the_body_limit(_request: Request, error: Exception) -> NoReturn:
    raise InvalidInputError(fields=("body",)) from error


def add_error_handlers(app: FastAPI, note: Callable[[str, str], Awaitable[None]]) -> None:
    async def refuse(_request: Request, error: Exception) -> JSONResponse:
        code, fields, params = _refusal(error)
        await note(code, params.get("asset", ""))

        return refusal_response(code, fields, params)

    app.add_exception_handler(status.HTTP_413_CONTENT_TOO_LARGE, _raise_past_the_body_limit)

    for refusal in (InvalidInputError, RequestValidationError, ProviderDownError, NoLiquidityError, *PLAIN_REFUSALS):
        app.add_exception_handler(refusal, refuse)
