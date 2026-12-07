from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class APIError(HTTPException):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(status_code, message)
        self.code = code


async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    code = exc.code if isinstance(exc, APIError) else {
        404: "not_found",
        405: "method_not_allowed",
    }.get(exc.status_code, "http_error")
    return JSONResponse(
        {"error": {"code": code, "message": exc.detail}},
        status_code=exc.status_code,
        headers=exc.headers,
    )


async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": "validation_error", "message": "Request validation failed."}},
        status_code=422,
    )


async def internal_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": "internal_error", "message": "An internal error occurred."}},
        status_code=500,
    )
