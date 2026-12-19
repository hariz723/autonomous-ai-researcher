"""Typed domain exceptions and RFC-7807 ProblemDetail FastAPI handlers."""

from typing import Any

import structlog
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

logger = structlog.get_logger(__name__)

ERROR_TYPE_BASE = "https://api.research-platform.local/errors"


class ProblemDetail(BaseModel):
    """RFC-7807-aligned error response payload."""

    type: str
    title: str
    status: int
    detail: str
    error_code: str
    correlation_id: str | None = None
    errors: list[dict[str, Any]] | None = None


class AppError(Exception):
    """Base application error serialized consistently by global FastAPI handlers."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "INTERNAL_ERROR"
    title: str = "Internal Server Error"

    def __init__(
        self,
        detail: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        title: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code
        if title is not None:
            self.title = title


class ValidationAppError(AppError):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_code = "VALIDATION_ERROR"
    title = "Validation Error"


class UnauthorizedError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "UNAUTHORIZED"
    title = "Authentication Required"


class ForbiddenError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    error_code = "FORBIDDEN"
    title = "Permission Denied"


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    error_code = "NOT_FOUND"
    title = "Resource Not Found"


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    error_code = "CONFLICT"
    title = "State Transition Conflict"


class PayloadTooLargeError(AppError):
    status_code = status.HTTP_413_CONTENT_TOO_LARGE
    error_code = "PAYLOAD_TOO_LARGE"
    title = "Payload Too Large"


class RateLimitedError(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "RATE_LIMITED"
    title = "Rate Limit Exceeded"


class DependencyUnavailableError(AppError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "DEPENDENCY_UNAVAILABLE"
    title = "Upstream Dependency Unavailable"


def _get_correlation_id(request: Request) -> str | None:
    return getattr(request.state, "correlation_id", None)


def _problem_response(
    *,
    status_code: int,
    error_code: str,
    title: str,
    detail: str,
    correlation_id: str | None,
    errors: list[dict[str, Any]] | None = None,
) -> JSONResponse:
    slug = error_code.lower().replace("_", "-")
    payload = ProblemDetail(
        type=f"{ERROR_TYPE_BASE}/{slug}",
        title=title,
        status=status_code,
        detail=detail,
        error_code=error_code,
        correlation_id=correlation_id,
        errors=errors,
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        media_type="application/problem+json",
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach global RFC-7807 exception handlers to the FastAPI instance."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        correlation_id = _get_correlation_id(request)
        logger.warning(
            "application_error",
            error_code=exc.error_code,
            status_code=exc.status_code,
            detail=exc.detail,
            path=request.url.path,
        )
        return _problem_response(
            status_code=exc.status_code,
            error_code=exc.error_code,
            title=exc.title,
            detail=exc.detail,
            correlation_id=correlation_id,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        correlation_id = _get_correlation_id(request)
        formatted_errors = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": err.get("msg", "Invalid value"),
                "type": err.get("type", "value_error"),
            }
            for err in exc.errors()
        ]
        return _problem_response(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="REQUEST_VALIDATION_FAILED",
            title="Request Validation Failed",
            detail="One or more request parameters failed validation.",
            correlation_id=correlation_id,
            errors=formatted_errors,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        correlation_id = _get_correlation_id(request)
        logger.exception(
            "unhandled_exception",
            path=request.url.path,
            exc_type=type(exc).__name__,
        )
        return _problem_response(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error_code="INTERNAL_SERVER_ERROR",
            title="Internal Server Error",
            detail="An unexpected internal error occurred.",
            correlation_id=correlation_id,
        )
