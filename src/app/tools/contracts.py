"""Uniform ToolResult envelopes, session context, timeout/retry wrapper, and telemetry."""

import asyncio
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import structlog
from opentelemetry import trace
from pydantic import BaseModel, Field

from app.core.logging import redact_sensitive_fields

logger = structlog.get_logger(__name__)
tracer = trace.get_tracer(__name__)

ToolErrorCode = Literal[
    "VALIDATION_ERROR",
    "TIMEOUT",
    "RATE_LIMITED",
    "PERMISSION_DENIED",
    "SSRF_BLOCKED",
    "NOT_FOUND",
    "SANDBOX_VIOLATION",
    "UPSTREAM_ERROR",
]


class ToolErrorInfo(BaseModel):
    """Structured non-crashing tool error detail."""

    code: ToolErrorCode
    message: str
    retryable: bool = False


class ToolResult(BaseModel):
    """Standardized JSON-serializable envelope returned by all custom & MCP tools."""

    ok: bool
    tool_name: str
    data: dict[str, Any] | list[Any] | None = None
    untrusted_content: bool = False
    citations: list[dict[str, Any]] = Field(default_factory=list)
    error: ToolErrorInfo | None = None
    duration_ms: int = 0
    correlation_id: str = ""


@dataclass(frozen=True)
class ToolSessionContext:
    """Server-bound immutable tenant & session context injected into in-process tools."""

    workspace_id: uuid.UUID
    user_id: uuid.UUID
    session_id: uuid.UUID
    attached_document_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple)
    correlation_id: str = ""
    agent_name: str = "system_agent"


class ToolExecutionError(Exception):
    """Structured exception caught by execute_with_retry_and_telemetry."""

    def __init__(
        self,
        code: ToolErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def sanitize_args_for_log(args: dict[str, Any]) -> dict[str, Any]:
    """Redact sensitive keys and truncate bulky args before telemetry logging."""
    redacted = dict(redact_sensitive_fields(None, "info", args))
    for k, v in list(redacted.items()):
        if isinstance(v, str) and len(v) > 200:
            redacted[k] = v[:200] + "...[truncated]"
    return redacted


async def execute_with_retry_and_telemetry(
    *,
    tool_name: str,
    transport: Literal["in_process", "mcp_streamable_http", "mcp_stdio"],
    timeout_seconds: float,
    max_retries: int,
    args: dict[str, Any],
    operation: Callable[[], Awaitable[ToolResult]],
    correlation_id: str = "",
    workspace_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
    agent_name: str = "unknown",
    audit_sink: list[dict[str, Any]] | None = None,
) -> ToolResult:
    """Execute a tool operation with timeout, jittered retries, OTel span, and JSON logging."""
    started = time.perf_counter()
    retry_count = 0
    last_error: ToolErrorInfo | None = None

    with tracer.start_as_current_span(f"tool.{tool_name}") as span:
        span.set_attribute("tool.name", tool_name)
        span.set_attribute("tool.transport", transport)
        if correlation_id:
            span.set_attribute("correlation_id", correlation_id)

        for attempt in range(max_retries + 1):
            try:
                result = await asyncio.wait_for(operation(), timeout=timeout_seconds)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                result.duration_ms = elapsed_ms
                result.correlation_id = correlation_id
                span.set_attribute("tool.ok", result.ok)
                _record_tool_telemetry(
                    tool_name=tool_name,
                    transport=transport,
                    duration_ms=elapsed_ms,
                    ok=result.ok,
                    error_code=result.error.code if result.error else None,
                    retry_count=retry_count,
                    args=args,
                    citation_count=len(result.citations),
                    correlation_id=correlation_id,
                    workspace_id=workspace_id,
                    session_id=session_id,
                    agent_name=agent_name,
                    audit_sink=audit_sink,
                )
                return result
            except TimeoutError:
                last_error = ToolErrorInfo(
                    code="TIMEOUT",
                    message=f"Tool '{tool_name}' exceeded {timeout_seconds}s timeout.",
                    retryable=True,
                )
            except ToolExecutionError as exc:
                last_error = ToolErrorInfo(
                    code=exc.code,
                    message=exc.message,
                    retryable=exc.retryable,
                )
            except Exception as exc:
                last_error = ToolErrorInfo(
                    code="UPSTREAM_ERROR",
                    message=f"{type(exc).__name__}: {exc}",
                    retryable=False,
                )

            if not last_error.retryable or attempt >= max_retries:
                break
            retry_count += 1
            delay = (0.5 * (2**attempt)) + random.uniform(0.0, 0.25)
            await asyncio.sleep(delay)

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        assert last_error is not None
        span.set_attribute("tool.ok", False)
        span.set_attribute("tool.error_code", last_error.code)
        _record_tool_telemetry(
            tool_name=tool_name,
            transport=transport,
            duration_ms=elapsed_ms,
            ok=False,
            error_code=last_error.code,
            retry_count=retry_count,
            args=args,
            citation_count=0,
            correlation_id=correlation_id,
            workspace_id=workspace_id,
            session_id=session_id,
            agent_name=agent_name,
            audit_sink=audit_sink,
        )
        return ToolResult(
            ok=False,
            tool_name=tool_name,
            error=last_error,
            duration_ms=elapsed_ms,
            correlation_id=correlation_id,
        )


def _record_tool_telemetry(
    *,
    tool_name: str,
    transport: str,
    duration_ms: int,
    ok: bool,
    error_code: str | None,
    retry_count: int,
    args: dict[str, Any],
    citation_count: int,
    correlation_id: str,
    workspace_id: uuid.UUID | None,
    session_id: uuid.UUID | None,
    agent_name: str,
    audit_sink: list[dict[str, Any]] | None,
) -> None:
    sanitized = sanitize_args_for_log(args)
    logger.info(
        "tool_executed",
        tool_name=tool_name,
        transport=transport,
        duration_ms=duration_ms,
        ok=ok,
        error_code=error_code,
        retry_count=retry_count,
        citation_count=citation_count,
        correlation_id=correlation_id,
        workspace_id=str(workspace_id) if workspace_id else None,
        session_id=str(session_id) if session_id else None,
        agent_name=agent_name,
        sanitized_args=sanitized,
    )
    if audit_sink is not None:
        audit_sink.append(
            {
                "tool_name": tool_name,
                "transport": transport,
                "sanitized_args": sanitized,
                "ok": ok,
                "duration_ms": duration_ms,
                "error_code": error_code,
                "retry_count": retry_count,
                "citation_count": citation_count,
            }
        )
