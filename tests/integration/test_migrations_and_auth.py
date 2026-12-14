"""Integration tests for Alembic migrations, JWT auth, RBAC, and workspace isolation."""

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

import pytest
from alembic import command
from alembic.config import Config
from fastapi import APIRouter, Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.api.deps import WorkspaceContext, get_workspace_context
from app.core.config import Settings
from app.main import create_app

TEST_DB_NAME = "researcher_test"
ADMIN_DB_URL = "postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/researcher"
TEST_DB_URL = f"postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/{TEST_DB_NAME}"


async def _recreate_test_database() -> None:
    engine = create_async_engine(ADMIN_DB_URL, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{TEST_DB_NAME}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}"))
            await conn.execute(text(f"CREATE DATABASE {TEST_DB_NAME}"))
    finally:
        await engine.dispose()


async def _drop_test_database() -> None:
    engine = create_async_engine(ADMIN_DB_URL, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{TEST_DB_NAME}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}"))
    finally:
        await engine.dispose()


@pytest.fixture
async def db_client() -> AsyncIterator[tuple[AsyncClient, Settings]]:
    """Provision clean researcher_test DB, run Alembic migrations, and yield test client."""
    await _recreate_test_database()
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)

    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")
    await asyncio.to_thread(command.downgrade, alembic_cfg, "base")
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    settings = Settings(
        env="test",
        database_url=TEST_DB_URL,
        log_level="WARNING",
        otel_enabled=False,
        langfuse_enabled=False,
    )
    app = create_app(settings)

    probe_router = APIRouter(prefix="/api/v1")

    @probe_router.get("/_test/workspace-check")
    async def workspace_check(
        ws_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    ) -> dict[str, str]:
        return {
            "workspace_id": str(ws_ctx.workspace.id),
            "workspace_role": ws_ctx.workspace_role,
        }

    app.include_router(probe_router)

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client, settings

    await _drop_test_database()


async def _promote_user_to_admin(database_url: str, email: str) -> None:
    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine) as session:
            await session.execute(
                text("UPDATE users SET role = 'admin' WHERE email = :email"),
                {"email": email},
            )
            await session.commit()
    finally:
        await engine.dispose()


async def test_auth_lifecycle_rbac_and_workspace_isolation(
    db_client: tuple[AsyncClient, Settings],
) -> None:
    client, settings = db_client

    # 1. Verify all 17 tables exist after Alembic roundtrip
    engine = create_async_engine(settings.database_url)
    try:
        async with engine.connect() as conn:
            res = await conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name <> 'alembic_version'"
                )
            )
            assert res.scalar_one() == 17
    finally:
        await engine.dispose()

    # 2. Register Alice & Bob
    reg_alice = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com",
            "full_name": "Alice Researcher",
            "password": "StrongPassword!123",
        },
    )
    assert reg_alice.status_code == 201
    alice_id = reg_alice.json()["id"]

    dup_alice = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com",
            "full_name": "Alice Duplicate",
            "password": "StrongPassword!123",
        },
    )
    assert dup_alice.status_code == 409

    reg_bob = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "bob@example.com",
            "full_name": "Bob Admin",
            "password": "StrongPassword!456",
        },
    )
    assert reg_bob.status_code == 201

    # 3. Login failure and success
    bad_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "WrongPassword"},
    )
    assert bad_login.status_code == 401

    login_alice = await client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "StrongPassword!123"},
    )
    assert login_alice.status_code == 200
    alice_tokens = login_alice.json()
    alice_headers = {"Authorization": f"Bearer {alice_tokens['access_token']}"}

    # 4. Profile & Update
    me_resp = await client.get("/api/v1/users/me", headers=alice_headers)
    assert me_resp.status_code == 200
    alice_ws_id = me_resp.json()["workspaces"][0]["id"]

    patch_me = await client.patch(
        "/api/v1/users/me",
        headers=alice_headers,
        json={"full_name": "Alice Lead"},
    )
    assert patch_me.status_code == 200
    assert patch_me.json()["full_name"] == "Alice Lead"

    # 5. Refresh rotation & reuse detection
    refresh_ok = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": alice_tokens["refresh_token"]},
    )
    assert refresh_ok.status_code == 200
    rotated_tokens = refresh_ok.json()
    assert rotated_tokens["refresh_token"] != alice_tokens["refresh_token"]

    reuse_attempt = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": alice_tokens["refresh_token"]},
    )
    assert reuse_attempt.status_code == 401

    # Reuse detection revoked the rotated token too
    revoked_followup = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": rotated_tokens["refresh_token"]},
    )
    assert revoked_followup.status_code == 401

    # 6. Logout flow
    login_alice2 = await client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "StrongPassword!123"},
    )
    alice_t2 = login_alice2.json()
    logout_resp = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {alice_t2['access_token']}"},
        json={"refresh_token": alice_t2["refresh_token"]},
    )
    assert logout_resp.status_code == 204
    after_logout = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": alice_t2["refresh_token"]},
    )
    assert after_logout.status_code == 401

    # 7. RBAC enforcement & Admin User Management
    forbidden_admin = await client.get("/api/v1/admin/users", headers=alice_headers)
    assert forbidden_admin.status_code == 403

    await _promote_user_to_admin(settings.database_url, "bob@example.com")
    login_bob = await client.post(
        "/api/v1/auth/login",
        json={"email": "bob@example.com", "password": "StrongPassword!456"},
    )
    bob_tokens = login_bob.json()
    bob_headers = {"Authorization": f"Bearer {bob_tokens['access_token']}"}

    admin_list = await client.get("/api/v1/admin/users", headers=bob_headers)
    assert admin_list.status_code == 200
    assert admin_list.json()["total"] == 2

    promote_alice = await client.patch(
        f"/api/v1/admin/users/{alice_id}",
        headers=bob_headers,
        json={"role": "reviewer"},
    )
    assert promote_alice.status_code == 200
    assert promote_alice.json()["role"] == "reviewer"

    # 8. Cross-tenant Workspace IDOR protection
    bob_own_ws = await client.get("/api/v1/_test/workspace-check", headers=bob_headers)
    assert bob_own_ws.status_code == 200

    bob_steal_alice_ws = await client.get(
        "/api/v1/_test/workspace-check",
        headers={**bob_headers, "X-Workspace-Id": alice_ws_id},
    )
    assert bob_steal_alice_ws.status_code == 403
