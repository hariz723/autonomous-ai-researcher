"""Layer 10 security hardening, fail-closed production settings, and header tests."""

from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.core.config import Settings, validate_deployment_secrets
from app.core.logging import REDACTED, redact_sensitive_fields
from app.core.telemetry import sanitize_trace_attributes
from app.main import create_app


def _valid_prod_kwargs() -> dict[str, Any]:
    return {
        "env": "production",
        "auth_mode": "jwt",
        "jwt_secret_key": SecretStr("prod-strong-random-jwt-secret-key-at-least-48-chars"),
        "mcp_internal_token": SecretStr("prod-strong-mcp-internal-bearer-secret-value"),
        "mcp_doc_token_secret": SecretStr("prod-strong-mcp-doc-hmac-secret-value"),
    }


def test_production_settings_fail_closed_on_insecure_defaults() -> None:
    """ENV=production rejects local dev auth and unrotated secret tokens."""
    with pytest.raises(ValueError, match="AUTH_MODE must be 'jwt'"):
        Settings(**{**_valid_prod_kwargs(), "auth_mode": "local_single_user"})

    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(
            **{
                **_valid_prod_kwargs(),
                "jwt_secret_key": SecretStr("dev-only-secret-key-change-before-production-32chars"),
            }
        )

    settings = Settings(
        **{
            **_valid_prod_kwargs(),
            "mcp_internal_token": SecretStr("dev-mcp-internal-token-change-in-production"),
        }
    )
    with pytest.raises(ValueError, match="MCP_INTERNAL_TOKEN"):
        validate_deployment_secrets(settings)


def test_log_and_telemetry_secret_redaction() -> None:
    """Nested credential fields are redacted before logs or telemetry export."""
    payload = {
        "user": "ada",
        "password": "secret-password",
        "headers": {"Authorization": "Bearer topsecret", "x-api-key": "k-123"},
        "nested": {"refresh_token": "tok-xyz", "safe": 42},
    }

    redacted_log = redact_sensitive_fields(None, "info", payload)
    assert redacted_log["password"] == REDACTED
    assert redacted_log["headers"]["Authorization"] == REDACTED
    assert redacted_log["headers"]["x-api-key"] == REDACTED
    assert redacted_log["nested"]["refresh_token"] == REDACTED
    assert redacted_log["nested"]["safe"] == 42

    redacted_trace = sanitize_trace_attributes(payload)
    assert redacted_trace["password"] == REDACTED
    assert redacted_trace["headers"]["Authorization"] == REDACTED
    assert redacted_trace["nested"]["safe"] == 42


@pytest.mark.asyncio
async def test_security_headers_and_rate_limit_429_enforcement() -> None:
    """Middleware injects security headers and enforces 429 RFC-7807 rate limiting."""
    settings = Settings(
        env="test",
        rate_limit_enabled=True,
        rate_limit_ip_requests_per_minute=5,
        ensure_qdrant_on_startup=False,
    )
    app = create_app(settings)

    class _FakeRedis:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}

        async def incr(self, key: str) -> int:
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

        async def expire(self, _key: str, _ttl: int) -> bool:
            return True

    class _FakeRedisMgr:
        def __init__(self) -> None:
            self.client = _FakeRedis()

    app.state.redis = _FakeRedisMgr()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r1 = await client.get("/api/v1/health/live")
        assert r1.status_code == 200
        assert r1.headers["X-Content-Type-Options"] == "nosniff"
        assert r1.headers["X-Frame-Options"] == "DENY"
        assert r1.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert r1.headers["X-Request-ID"].startswith("req_")

        # Health route stays exempt from rate limit; non-health route enforces IP limit of 5/min
        for _ in range(5):
            r_ok = await client.get("/api/v1/nonexistent")
            assert r_ok.status_code == 404
        r_limited = await client.get("/api/v1/nonexistent")
        assert r_limited.status_code == 429
        assert r_limited.headers["Retry-After"] == "60"
        body = r_limited.json()
        assert body["error_code"] == "RATE_LIMITED"
