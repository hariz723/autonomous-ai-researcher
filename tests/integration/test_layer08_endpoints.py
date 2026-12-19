"""Integration tests for Layer 08 FastAPI endpoints, SSE, exports, knowledge, & settings."""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from qdrant_client import AsyncQdrantClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.cache.redis_client import RedisManager
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.db.repositories.quality_repo import QualityRepository
from app.db.repositories.research_repo import ResearchRepository
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.workspace_repo import WorkspaceRepository
from app.main import create_app
from app.memory.qdrant_collections import KnowledgeVectorStore, QdrantCollectionManager
from app.orchestration.schemas import CandidateKnowledgeClaim
from app.services.knowledge_service import KnowledgeService

TEST_DB_NAME = "researcher_layer08_test"
ADMIN_DB_URL = "postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/researcher"
TEST_DB_URL = (
    f"postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/{TEST_DB_NAME}"
)


class _DeterministicEmbedder:
    model_name = "deterministic-l8-embedder"
    dimensions = 64

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for txt in texts:
            vec = [0.0] * self.dimensions
            for idx, ch in enumerate(txt.lower().encode("utf-8")):
                vec[idx % self.dimensions] += ((ch % 29) + 1) / 30.0
            norm = sum(v * v for v in vec) ** 0.5 or 1.0
            vectors.append([v / norm for v in vec])
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text]))[0]


async def _exec_admin_sql(sql: str) -> None:
    engine = create_async_engine(ADMIN_DB_URL, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{TEST_DB_NAME}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(sql))
    finally:
        await engine.dispose()


@pytest.fixture
async def layer08_env() -> AsyncIterator[
    tuple[Settings, async_sessionmaker[AsyncSession], RedisManager, AsyncQdrantClient, str]
]:
    await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")
    await _exec_admin_sql(f"CREATE DATABASE {TEST_DB_NAME}")

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    know_col = f"test_l8_knowledge_{uuid.uuid4().hex[:8]}"
    settings = Settings(
        env="test",
        database_url=TEST_DB_URL,
        redis_url="redis://localhost:6379/11",
        qdrant_url="http://localhost:6333",
        qdrant_knowledge_collection=know_col,
        ollama_embedding_dim=64,
        rate_limit_enabled=True,
        rate_limit_requests_per_minute=100,
    )
    engine = create_async_engine(TEST_DB_URL, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    redis_mgr = RedisManager(settings)
    await redis_mgr.client.flushdb()
    qdrant = AsyncQdrantClient(url=settings.qdrant_url, timeout=10.0, check_compatibility=False)
    await QdrantCollectionManager(qdrant, knowledge_collection=know_col).ensure_collections(64)

    try:
        yield settings, session_factory, redis_mgr, qdrant, know_col
    finally:
        await qdrant.delete_collection(know_col)
        await qdrant.close()
        await redis_mgr.client.flushdb()
        await redis_mgr.close()
        await engine.dispose()
        await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")


@pytest.mark.asyncio
async def test_layer08_full_api_idor_hitl_race_exports_and_knowledge(layer08_env) -> None:
    settings, session_factory, _redis_mgr, qdrant, know_col = layer08_env

    async with session_factory() as db:
        alice = await UserRepository(db).create(
            email="alice@layer08.local",
            password_hash=hash_password("SecretPass123!"),
            full_name="Alice",
            role="admin",
        )
        bob = await UserRepository(db).create(
            email="bob@layer08.local",
            password_hash=hash_password("SecretPass123!"),
            full_name="Bob",
            role="researcher",
        )
        ws_a = await WorkspaceRepository(db).create_workspace_with_owner(
            name="WS A", slug="ws-a-l8", owner_id=alice.id
        )
        ws_b = await WorkspaceRepository(db).create_workspace_with_owner(
            name="WS B", slug="ws-b-l8", owner_id=bob.id
        )
        await db.commit()

    alice_token = create_access_token(user_id=alice.id, role=alice.role, settings=settings)
    bob_token = create_access_token(user_id=bob.id, role=bob.role, settings=settings)
    headers_alice = {
        "Authorization": f"Bearer {alice_token}",
        "X-Workspace-Id": str(ws_a.id),
    }
    headers_bob = {
        "Authorization": f"Bearer {bob_token}",
        "X-Workspace-Id": str(ws_b.id),
    }

    app = create_app(settings)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        AsyncClient(transport=transport, base_url="http://testserver") as client,
        app.router.lifespan_context(app),
    ):
        # 1. Create run in WS A -> 202
        r_run = await client.post(
            "/api/v1/runs",
            headers=headers_alice,
            json={
                "title": "Integration Benchmark",
                "prompt": "Evaluate Layer 08 FastAPI endpoints end-to-end.",
                "execution_mode": "supervised",
                "research_depth": "standard",
            },
        )
        assert r_run.status_code == 202
        sess_id = uuid.UUID(r_run.json()["session_id"])

        # Bob in WS B cannot access Alice's run -> 404 (IDOR protection)
        assert (await client.get(f"/api/v1/runs/{sess_id}", headers=headers_bob)).status_code == 404

        # Transition session to awaiting_approval + create approved report + knowledge entry
        async with session_factory() as db:
            res_repo = ResearchRepository(db)
            qual_repo = QualityRepository(db)
            sess_row = await res_repo.get_session(sess_id, workspace_id=ws_a.id)
            assert sess_row is not None
            await res_repo.transition_session_optimistic(
                sess_id,
                workspace_id=ws_a.id,
                expected_status="queued",
                expected_version=sess_row.version,
                new_status="awaiting_approval",
            )
            rep_row = await qual_repo.create_report_version(
                session_id=sess_id,
                workspace_id=ws_a.id,
                title="Integration Report",
                executive_summary="All gates verified.",
                structured_payload={"methodology": "Integration", "sections": []},
                markdown_content="# Integration Report\n\nAll gates verified.\n",
                approval_status="pending_approval",
            )
            await db.commit()

        # 2. Stale HITL decision -> 409 Conflict, valid decision -> 200
        assert (
            await client.post(
                f"/api/v1/runs/{sess_id}/decision",
                headers=headers_alice,
                json={
                    "gate_type": "report_approval",
                    "decision": "approved",
                    "expected_version": 999,
                },
            )
        ).status_code == 409
        r_dec = await client.post(
            f"/api/v1/runs/{sess_id}/decision",
            headers=headers_alice,
            json={
                "gate_type": "report_approval",
                "decision": "approved",
                "expected_version": 2,
            },
        )
        assert r_dec.status_code == 200

        # 3. Export approved report in MD/JSON/PDF/DOCX
        for fmt in ("markdown", "json", "pdf", "docx"):
            r_dl = await client.get(
                f"/api/v1/reports/{rep_row.id}/download?format={fmt}",
                headers=headers_alice,
            )
            assert r_dl.status_code == 200

        # 4. Knowledge CRUD + Qdrant sync
        async with session_factory() as db:
            k_svc = KnowledgeService(
                db_session=db,
                vector_store=KnowledgeVectorStore(qdrant, collection_name=know_col),
                embedder=_DeterministicEmbedder(),
            )
            await k_svc.commit_verified_claims(
                workspace_id=ws_a.id,
                session_id=sess_id,
                claims=[
                    CandidateKnowledgeClaim(
                        claim_text="Layer 08 enforces workspace isolation.",
                        topic="Security",
                        supporting_citation_ids=["C-001"],
                    )
                ],
            )
            await db.commit()

        r_klist = await client.get("/api/v1/knowledge", headers=headers_alice)
        assert r_klist.status_code == 200
        assert r_klist.json()["total"] == 1
        assert (await client.get("/api/v1/knowledge", headers=headers_bob)).json()["total"] == 0

        # 5. Settings runtime & admin threshold override
        r_set = await client.patch(
            "/api/v1/settings/thresholds",
            headers=headers_alice,
            json={"eval_min_overall_score": 0.88},
        )
        assert r_set.status_code == 200
        assert r_set.json()["eval_min_overall_score"] == 0.88
