"""Structured exception types and FastAPI error handlers returning ErrorEnvelope."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from quantour.analytics.schemas import ComparabilityError, DiagnosticMessage
from quantour.api.schemas import DiagnosticMessageModel, ErrorDetailModel, ErrorEnvelope
from quantour.api.utils import sanitize_json_value


class QuantourApiError(Exception):
    """Base API exception serialized into a standardized ErrorEnvelope."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        code: str,
        diagnostics: list[DiagnosticMessageModel] | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.diagnostics = list(diagnostics or [])
        self.details = sanitize_json_value(details or {})


class UnsupportedIndustryError(QuantourApiError):
    """Raised when an unimplemented or unknown industry vertical is requested."""

    def __init__(self, industry_id: str, supported_industries: list[str]) -> None:
        super().__init__(
            f"Unsupported industry '{industry_id}'. Implemented industries: {supported_industries}.",
            status_code=status.HTTP_404_NOT_FOUND,
            code="UNSUPPORTED_INDUSTRY",
            details={
                "industry_id": industry_id,
                "supported_industries": supported_industries,
            },
        )


class ResourceNotFoundError(QuantourApiError):
    """Raised when a requested catalog identifier, observation, or source does not exist."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "RESOURCE_NOT_FOUND",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_404_NOT_FOUND,
            code=code,
            details=details,
        )


class InvalidParameterError(QuantourApiError):
    """Raised when query or path parameters fail domain validation."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "INVALID_PARAMETER",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_400_BAD_REQUEST,
            code=code,
            details=details,
        )


class RateLimitExceededError(QuantourApiError):
    """Raised when AI Analyst request-per-minute limits are exceeded."""

    def __init__(
        self,
        message: str = "AI Analyst request rate limit exceeded. Please wait before retrying.",
        *,
        code: str = "ANALYST_RATE_LIMIT_EXCEEDED",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code=code,
            details=details,
        )


def _diagnostic_to_model(diag: DiagnosticMessage) -> DiagnosticMessageModel:
    severity = diag.severity if diag.severity in {"INFO", "WARNING", "ERROR"} else "WARNING"
    return DiagnosticMessageModel(
        code=str(diag.code),
        severity=severity,  # type: ignore[arg-type]
        message=str(diag.message),
        details=sanitize_json_value(diag.details or {}),
    )


def _error_response(
    request: Request,
    *,
    status_code: int,
    code: str,
    message: str,
    diagnostics: list[DiagnosticMessageModel] | None = None,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    envelope = ErrorEnvelope(
        error=ErrorDetailModel(
            code=code,
            message=message,
            status_code=status_code,
            path=str(request.url.path),
            diagnostics=list(diagnostics or []),
            details=sanitize_json_value(details or {}),
        )
    )
    return JSONResponse(status_code=status_code, content=envelope.model_dump(mode="json"))


def register_exception_handlers(app: FastAPI) -> None:
    """Attach structured ErrorEnvelope handlers to a FastAPI application."""

    @app.exception_handler(UnsupportedIndustryError)
    async def _handle_unsupported_industry(
        request: Request, exc: UnsupportedIndustryError
    ) -> JSONResponse:
        return _error_response(
            request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            diagnostics=exc.diagnostics,
            details=exc.details,
        )

    @app.exception_handler(ResourceNotFoundError)
    async def _handle_resource_not_found(
        request: Request, exc: ResourceNotFoundError
    ) -> JSONResponse:
        return _error_response(
            request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            diagnostics=exc.diagnostics,
            details=exc.details,
        )

    @app.exception_handler(InvalidParameterError)
    async def _handle_invalid_parameter(
        request: Request, exc: InvalidParameterError
    ) -> JSONResponse:
        return _error_response(
            request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            diagnostics=exc.diagnostics,
            details=exc.details,
        )

    @app.exception_handler(RateLimitExceededError)
    async def _handle_rate_limit(
        request: Request, exc: RateLimitExceededError
    ) -> JSONResponse:
        return _error_response(
            request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            diagnostics=exc.diagnostics,
            details=exc.details,
        )

    @app.exception_handler(QuantourApiError)
    async def _handle_quantour_api_error(
        request: Request, exc: QuantourApiError
    ) -> JSONResponse:
        return _error_response(
            request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            diagnostics=exc.diagnostics,
            details=exc.details,
        )

    @app.exception_handler(ComparabilityError)
    async def _handle_comparability_error(
        request: Request, exc: ComparabilityError
    ) -> JSONResponse:
        diags = [_diagnostic_to_model(d) for d in exc.diagnostics]
        return _error_response(
            request,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="COMPARABILITY_ERROR",
            message=str(exc),
            diagnostics=diags,
            details={"diagnostic_count": len(diags)},
        )

    @app.exception_handler(PermissionError)
    async def _handle_permission_error(
        request: Request, exc: PermissionError
    ) -> JSONResponse:
        settings = request.app.state.settings
        message = "Write operations are prohibited on read-only analytics connections."
        return _error_response(
            request,
            status_code=status.HTTP_403_FORBIDDEN,
            code="READONLY_PERMISSION_DENIED",
            message=message if settings.deployment_mode == "public" else str(exc) or message,
        )

    @app.exception_handler(FileNotFoundError)
    async def _handle_database_unavailable(
        request: Request, exc: FileNotFoundError
    ) -> JSONResponse:
        settings = request.app.state.settings
        message = "Analytics DuckDB database is unavailable."
        return _error_response(
            request,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="DATABASE_UNAVAILABLE",
            message=message if settings.deployment_mode == "public" else str(exc) or message,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        raw_errors = exc.errors()
        diags: list[DiagnosticMessageModel] = []
        clean_errors: list[dict[str, Any]] = []
        for err in raw_errors:
            loc = ".".join(str(part) for part in err.get("loc", ()))
            msg = str(err.get("msg", "Invalid request parameter"))
            err_type = str(err.get("type", "validation_error"))
            diags.append(
                DiagnosticMessageModel(
                    code="REQUEST_VALIDATION_ERROR",
                    severity="ERROR",
                    message=f"{loc}: {msg}" if loc else msg,
                    details={"location": loc, "type": err_type},
                )
            )
            clean_errors.append({"location": loc, "message": msg, "type": err_type})
        return _error_response(
            request,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="REQUEST_VALIDATION_ERROR",
            message="One or more request parameters failed validation.",
            diagnostics=diags,
            details={"errors": clean_errors},
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected_error(
        request: Request, exc: Exception
    ) -> JSONResponse:
        return _error_response(
            request,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="INTERNAL_SERVER_ERROR",
            message="An internal read-only processing error occurred.",
        )
