"""Consistent structured JSON error responses and FastAPI exception handlers."""

from __future__ import annotations

from datetime import UTC, datetime
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.rate_limit import RateLimitExceededError

logger = logging.getLogger("medisync.api")

_STATUS_TO_CODE: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "UNPROCESSABLE_ENTITY",
    429: "RATE_LIMIT_EXCEEDED",
    500: "INTERNAL_ERROR",
    503: "SERVICE_UNAVAILABLE",
}


def build_error_payload(
    *,
    status_code: int,
    code: str,
    message: str,
    path: str,
    details: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the canonical MediSync error response envelope."""
    error_obj: dict[str, Any] = {
        "code": code,
        "message": message,
        "status_code": status_code,
        "path": path,
        "timestamp": datetime.now(UTC).isoformat(),
    }
    if details:
        error_obj["details"] = details

    # Keep top-level string ``detail`` alongside structured ``error`` for FastAPI/client compatibility.
    return {
        "error": error_obj,
        "detail": message,
    }


def _format_validation_details(exc: RequestValidationError) -> tuple[str, list[dict[str, Any]]]:
    details: list[dict[str, Any]] = []
    messages: list[str] = []
    for err in exc.errors():
        loc_parts = [str(part) for part in err.get("loc", ()) if part != "body"]
        field = ".".join(loc_parts) if loc_parts else "request"
        msg = str(err.get("msg", "Invalid value"))
        err_type = str(err.get("type", "validation_error"))
        details.append({"field": field, "message": msg, "type": err_type})
        messages.append(f"{field}: {msg}")
    summary = "; ".join(messages) if messages else "Request validation failed."
    return summary, details


def register_exception_handlers(application: FastAPI) -> None:
    """Attach uniform JSON error handlers to a FastAPI application instance."""

    @application.exception_handler(RateLimitExceededError)
    async def handle_rate_limit(request: Request, exc: RateLimitExceededError) -> JSONResponse:
        payload = build_error_payload(
            status_code=429,
            code="RATE_LIMIT_EXCEEDED",
            message=str(exc),
            path=request.url.path,
        )
        return JSONResponse(
            status_code=429,
            content=payload,
            headers={
                "Retry-After": str(exc.retry_after_seconds),
                "X-RateLimit-Limit": str(exc.limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(exc.reset_epoch),
            },
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        summary, details = _format_validation_details(exc)
        payload = build_error_payload(
            status_code=422,
            code="VALIDATION_ERROR",
            message=summary,
            path=request.url.path,
            details=details,
        )
        return JSONResponse(status_code=422, content=payload)

    @application.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = _STATUS_TO_CODE.get(exc.status_code, f"HTTP_{exc.status_code}")
        message = str(exc.detail) if exc.detail else "Request error."
        payload = build_error_payload(
            status_code=exc.status_code,
            code=code,
            message=message,
            path=request.url.path,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=payload,
            headers=getattr(exc, "headers", None),
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
        payload = build_error_payload(
            status_code=500,
            code="INTERNAL_ERROR",
            message="An unexpected internal server error occurred.",
            path=request.url.path,
        )
        return JSONResponse(status_code=500, content=payload)
