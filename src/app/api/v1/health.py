"""Liveness and dependency readiness endpoints."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Protocol

import httpx
import redis.asyncio as aioredis
import structlog
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.schemas.health import DependencyCheck, LivenessResponse, ReadinessResponse

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/health", tags=["Health"])


class HealthChecker(Protocol):
    """Protocol for dependency readiness probes (injectable for tests)."""

    async def check_all(self, settings: Settings) -> tuple[bool, dict[str, DependencyCheck]]: ...


async def _timed_probe(
    fn: Callable[[], Awaitable[str | None]],
    *,
    timeout: float,
    optional: bool = False,
) -> DependencyCheck:
    start = time.perf_counter()
    try:
        detail = await asyncio.wait_for(fn(), timeout=timeout)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        return DependencyCheck(status="ok", latency_ms=elapsed_ms, detail=detail)
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        check_status = "degraded_optional" if optional else "unhealthy"
        return DependencyCheck(
            status=check_status,
            latency_ms=elapsed_ms,
            detail=f"{type(exc).__name__}: {exc}",
        )


class DefaultHealthChecker:
    """Runs live async readiness checks against PostgreSQL, Redis, Qdrant, and Ollama."""

    async def _probe_postgres(self, database_url: str) -> str:
        engine = create_async_engine(database_url, pool_pre_ping=True)
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return "reachable"
        finally:
            await engine.dispose()

    async def _probe_redis(self, redis_url: str) -> str:
        client = aioredis.from_url(redis_url)  # type: ignore[no-untyped-call]
        try:
            await client.ping()
            return "pong"
        finally:
            await client.aclose()

    async def _probe_http(self, url: str) -> str:
        async with httpx.AsyncClient() as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return f"http_{resp.status_code}"

    async def check_all(self, settings: Settings) -> tuple[bool, dict[str, DependencyCheck]]:
        timeout = settings.health_probe_timeout_seconds
        results = await asyncio.gather(
            _timed_probe(lambda: self._probe_postgres(settings.database_url), timeout=timeout),
            _timed_probe(lambda: self._probe_redis(settings.redis_url), timeout=timeout),
            _timed_probe(
                lambda: self._probe_http(f"{settings.qdrant_url.rstrip('/')}/readyz"),
                timeout=timeout,
            ),
            _timed_probe(
                lambda: self._probe_http(f"{settings.ollama_base_url.rstrip('/')}/api/tags"),
                timeout=timeout,
                optional=not settings.ollama_required_for_ready,
            ),
        )
        names = ("postgres", "redis", "qdrant", "ollama")
        checks = dict(zip(names, results, strict=True))
        all_required_healthy = all(check.status != "unhealthy" for check in checks.values())
        return all_required_healthy, checks


def get_settings_dep(request: Request) -> Settings:
    """Read Settings bound to FastAPI app state."""
    settings: Settings = request.app.state.settings
    return settings


def get_health_checker(request: Request) -> HealthChecker:
    """Return configured HealthChecker from app state or default implementation."""
    checker: HealthChecker | None = getattr(request.app.state, "health_checker", None)
    return checker if checker is not None else DefaultHealthChecker()


@router.get("/live", response_model=LivenessResponse, status_code=status.HTTP_200_OK)
async def liveness() -> LivenessResponse:
    """Verify the FastAPI process is alive."""
    return LivenessResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def readiness(
    response: Response,
    settings: Annotated[Settings, Depends(get_settings_dep)],
    checker: Annotated[HealthChecker, Depends(get_health_checker)],
) -> ReadinessResponse:
    """Check readiness of PostgreSQL, Redis, Qdrant, and Ollama dependencies."""
    ready, checks = await checker.check_all(settings)
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        logger.warning("readiness_check_degraded", checks={k: v.status for k, v in checks.items()})
        return ReadinessResponse(status="degraded", checks=checks)
    return ReadinessResponse(status="ready", checks=checks)
