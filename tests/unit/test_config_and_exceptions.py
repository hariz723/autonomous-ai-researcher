"""Unit tests for Settings validation, exception hierarchy, and log secret redaction."""

import pytest
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import REDACTED, redact_sensitive_fields
from app.main import create_app


def test_production_rejects_local_single_user_auth() -> None:
    with pytest.raises(ValidationError, match="AUTH_MODE must be 'jwt'"):
        Settings(
            env="production",
            auth_mode="local_single_user",
            jwt_secret_key=SecretStr("a-very-strong-unique-production-secret-key-64chars"),
        )


def test_production_rejects_default_or_short_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            env="production",
            auth_mode="jwt",
            jwt_secret_key=SecretStr("short-key"),
        )


def test_production_accepts_valid_jwt_config() -> None:
    settings = Settings(
        env="production",
        auth_mode="jwt",
        jwt_secret_key=SecretStr("x9K2mP7qR4vW8yZ1aB3cD5eF6gH9jL0nP2qR5tV8wX"),
    )
    assert settings.env == "production"
    assert settings.auth_mode == "jwt"


def test_redact_sensitive_fields_masks_nested_secrets() -> None:
    event = {
        "event": "user_login",
        "password": "my-secret-password",
        "headers": {"Authorization": "Bearer secret-jwt", "X-Request-ID": "req_123"},
        "nested": {"api_key": "sk-12345", "safe": "ok"},
    }
    sanitized = redact_sensitive_fields(None, "info", event)
    assert sanitized["password"] == REDACTED
    assert sanitized["headers"]["Authorization"] == REDACTED
    assert sanitized["headers"]["X-Request-ID"] == "req_123"
    assert sanitized["nested"]["api_key"] == REDACTED
    assert sanitized["nested"]["safe"] == "ok"


async def test_app_error_and_unhandled_error_return_problem_detail(
    test_settings: Settings,
) -> None:
    app = create_app(test_settings)
    test_router = APIRouter()

    @test_router.get("/boom-conflict")
    async def boom_conflict() -> None:
        raise ConflictError("Already approved.")

    @test_router.get("/boom-not-found")
    async def boom_not_found() -> None:
        raise NotFoundError("Run missing.")

    @test_router.get("/boom-unhandled")
    async def boom_unhandled() -> None:
        raise RuntimeError("sensitive internal stack detail")

    app.include_router(test_router)
    transport = ASGITransport(app=app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        r1 = await client.get("/boom-conflict", headers={"X-Request-ID": "req_test1"})
        assert r1.status_code == 409
        assert r1.headers["content-type"].startswith("application/problem+json")
        body1 = r1.json()
        assert body1["error_code"] == "CONFLICT"
        assert body1["correlation_id"] == "req_test1"

        r2 = await client.get("/boom-not-found")
        assert r2.status_code == 404
        assert r2.json()["error_code"] == "NOT_FOUND"

        r3 = await client.get("/boom-unhandled")
        assert r3.status_code == 500
        body3 = r3.json()
        assert body3["error_code"] == "INTERNAL_SERVER_ERROR"
        assert "sensitive internal stack detail" not in body3["detail"]
