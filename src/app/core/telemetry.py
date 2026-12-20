"""OpenTelemetry and Langfuse observability lifecycle helpers."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import structlog
from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.core.config import Settings
from app.core.logging import REDACTED, SENSITIVE_KEY_FRAGMENTS

logger = structlog.get_logger(__name__)


def sanitize_trace_attributes(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively redact sensitive attributes before exporting telemetry/LLM traces."""
    sanitized: dict[str, Any] = {}
    for key, value in payload.items():
        lower_key = key.lower()
        if any(fragment in lower_key for fragment in SENSITIVE_KEY_FRAGMENTS):
            sanitized[key] = REDACTED
        elif isinstance(value, Mapping):
            sanitized[key] = sanitize_trace_attributes(value)
        else:
            sanitized[key] = value
    return sanitized


@dataclass
class TelemetryHandle:
    """Holds initialized observability providers for clean shutdown."""

    tracer_provider: TracerProvider | None = None
    langfuse_client: Any = None
    fastapi_instrumented: bool = False
    otlp_exporter_configured: bool = False

    def shutdown(self) -> None:
        """Flush and tear down active telemetry exporters safely."""
        if self.langfuse_client is not None:
            try:
                self.langfuse_client.flush()
            except Exception:
                logger.warning("langfuse_flush_failed")
        if self.tracer_provider is not None:
            try:
                self.tracer_provider.shutdown()
            except Exception:
                logger.warning("otel_shutdown_failed")


def _configure_otlp_exporter(provider: TracerProvider, endpoint: str) -> bool:
    """Attach OTLP span exporter when endpoint is configured, degrading safely offline."""
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter(endpoint=endpoint)
        provider.add_span_processor(BatchSpanProcessor(exporter))
        return True
    except Exception as exc:
        logger.warning("otel_otlp_exporter_init_failed", endpoint=endpoint, error=str(exc))
        return False


def setup_telemetry(app: FastAPI, settings: Settings) -> TelemetryHandle:
    """Initialize OpenTelemetry and Langfuse when enabled, degrading safely if unconfigured."""
    handle = TelemetryHandle()

    if settings.otel_enabled:
        resource = Resource.create({"service.name": settings.app_name})
        provider = TracerProvider(resource=resource)
        if settings.otel_exporter_otlp_endpoint:
            handle.otlp_exporter_configured = _configure_otlp_exporter(
                provider, settings.otel_exporter_otlp_endpoint
            )
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
        handle.tracer_provider = provider
        handle.fastapi_instrumented = True
        logger.info(
            "otel_initialized",
            otlp_endpoint=settings.otel_exporter_otlp_endpoint or "none",
            otlp_exporter_configured=handle.otlp_exporter_configured,
        )

    if settings.langfuse_enabled:
        if (
            settings.langfuse_public_key is not None
            and settings.langfuse_secret_key is not None
            and settings.langfuse_host
        ):
            try:
                from langfuse import Langfuse

                handle.langfuse_client = Langfuse(
                    public_key=settings.langfuse_public_key.get_secret_value(),
                    secret_key=settings.langfuse_secret_key.get_secret_value(),
                    host=settings.langfuse_host,
                )
                logger.info("langfuse_initialized", host=settings.langfuse_host)
            except Exception as exc:
                logger.warning("langfuse_init_failed", error=str(exc))
        else:
            logger.warning("langfuse_enabled_but_missing_credentials")

    return handle
