from enum import StrEnum

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from cambista.domain.refusal import InvalidInputError


class ErrorCode(StrEnum):
    VALIDATION = "VALIDATION"


class ErrorBody(BaseModel):
    code: ErrorCode
    fields: list[str]
    params: dict[str, str]


def _validation(fields: list[str], params: dict[str, str]) -> JSONResponse:
    body = ErrorBody(code=ErrorCode.VALIDATION, fields=fields, params=params)

    return JSONResponse(body.model_dump(mode="json"), status_code=status.HTTP_422_UNPROCESSABLE_CONTENT)


async def _refuse_input(_request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, InvalidInputError):
        raise error

    return _validation(list(error.fields), error.params)


async def _refuse_request(_request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, RequestValidationError):
        raise error

    return _validation(list(dict.fromkeys(str(detail["loc"][-1]) for detail in error.errors())), {})


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(InvalidInputError, _refuse_input)
    app.add_exception_handler(RequestValidationError, _refuse_request)
