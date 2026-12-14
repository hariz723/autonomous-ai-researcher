"""Health check request and response schemas."""

from typing import Literal

from pydantic import BaseModel


class LivenessResponse(BaseModel):
    """Process liveness status."""

    status: Literal["ok"] = "ok"


class DependencyCheck(BaseModel):
    """Health result for a single infrastructure dependency."""

    status: Literal["ok", "unhealthy", "degraded_optional"]
    latency_ms: float
    detail: str | None = None


class ReadinessResponse(BaseModel):
    """Aggregated dependency readiness status."""

    status: Literal["ready", "degraded"]
    checks: dict[str, DependencyCheck]
