"""Shared Pytest fixtures for unit and API integration tests."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    """Return isolated test Settings without requiring external services by default."""
    return Settings(
        env="test",
        log_level="WARNING",
        otel_enabled=False,
        langfuse_enabled=False,
        ollama_required_for_ready=False,
    )


@pytest.fixture
async def api_client(test_settings: Settings) -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient wired to a fresh FastAPI test app."""
    app = create_app(test_settings)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
