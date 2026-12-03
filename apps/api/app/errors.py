"""Error responses in the shape from docs/05:

{ "error": { "code": "snake_case_code", "message": "Human text", "details": {} } }
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.providers.errors import BudgetExceeded, ProviderError

_STATUS_TO_CODE = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
    502: "provider_error",
}


class ApiError(Exception):
    """Raise from services/routes to return a structured error."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details or {}}}


async def _api_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return JSONResponse(
        status_code=exc.status_code, content=error_body(exc.code, exc.message, exc.details)
    )


async def _http_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _STATUS_TO_CODE.get(exc.status_code, "http_error")
    return JSONResponse(
        status_code=exc.status_code,
        content=error_body(code, str(exc.detail)),
        headers=getattr(exc, "headers", None),
    )


async def _validation_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    # Only field locations and messages; never echo the submitted values back.
    fields = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
    return JSONResponse(
        status_code=422,
        content=error_body("validation_error", "Request is not valid", {"fields": fields}),
    )


async def _budget_exceeded_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, BudgetExceeded)
    if exc.scope == "global":
        message = "The platform's monthly spending cap has been reached. Ask an administrator."
        details: dict[str, Any] = {"scope": "global"}
    else:
        message = "This would go over the organization's monthly budget. An owner can raise it."
        details = {
            "scope": "org",
            "budget_usd": str(exc.budget_usd),
            "spent_usd": str(exc.spent_usd),
            "reserved_usd": str(exc.reserved_usd),
            "estimate_usd": str(exc.estimate_usd),
        }
    return JSONResponse(status_code=409, content=error_body("budget_exceeded", message, details))


async def _provider_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ProviderError)
    # exc.detail may hold vendor text; it is logged by the provider layer, not returned.
    return JSONResponse(
        status_code=exc.status,
        content=error_body(exc.code, str(exc), {"provider": exc.provider}),
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(BudgetExceeded, _budget_exceeded_handler)
    app.add_exception_handler(ProviderError, _provider_error_handler)
    app.add_exception_handler(ApiError, _api_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
