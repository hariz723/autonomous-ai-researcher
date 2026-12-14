"""Integration tests for FastAPI health endpoints, headers, and error envelopes."""

from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app
from app.schemas.health import DependencyCheck


class _StubHealthChecker:
    def __init__(self, ready: bool) -> None:
        self._ready = ready

    async def check_all(self, settings: Settings) -> tuple[bool, dict[str, DependencyCheck]]:
        if self._ready:
            return True, {
                "postgres": DependencyCheck(status="ok", latency_ms=1.2, detail="reachable"),
                "redis": DependencyCheck(status="ok", latency_ms=0.8, detail="pong"),
                "qdrant": DependencyCheck(status="ok", latency_ms=1.5, detail="http_200"),
                "ollama": DependencyCheck(status="ok", latency_ms=2.1, detail="http_200"),
            }
        return False, {
            "postgres": DependencyCheck(status="ok", latency_ms=1.0, detail="reachable"),
            "redis": DependencyCheck(
                status="unhealthy", latency_ms=5.0, detail="ConnectionError: down"
            ),
            "qdrant": DependencyCheck(status="ok", latency_ms=1.4, detail="http_200"),
            "ollama": DependencyCheck(
                status="degraded_optional", latency_ms=2.0, detail="ConnectError"
            ),
        }


async def test_liveness_returns_ok_and_security_headers(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-request-id"].startswith("req_")


async def test_readiness_returns_200_when_dependencies_ready(test_settings: Settings) -> None:
    app = create_app(test_settings)
    app.state.health_checker = _StubHealthChecker(ready=True)
    transport = ASGITransport(app=app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    assert data["checks"]["postgres"]["status"] == "ok"


async def test_readiness_returns_503_when_required_dependency_unhealthy(
    test_settings: Settings,
) -> None:
    app = create_app(test_settings)
    app.state.health_checker = _StubHealthChecker(ready=False)
    transport = ASGITransport(app=app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "degraded"
    assert data["checks"]["redis"]["status"] == "unhealthy"
