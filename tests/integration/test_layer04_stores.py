"""Integration tests for Layer 04: PostgreSQL, Redis, Qdrant, and KnowledgeService."""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from qdrant_client import AsyncQdrantClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.cache.coordination import RedisCoordinator
from app.cache.event_bus import RunEventBus, run_events_channel
from app.cache.redis_client import RedisManager
from app.core.config import Settings
from app.core.exceptions import ConflictError
from app.core.security import hash_password
from app.db.repositories.quality_repo import QualityRepository
from app.db.repositories.research_repo import ResearchRepository
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.workspace_repo import WorkspaceRepository
from app.memory.qdrant_collections import KnowledgeVectorStore, QdrantCollectionManager
from app.orchestration.persistence import AsyncPGCheckpointBackend, PostgresFlowPersistence
from app.orchestration.schemas import CandidateKnowledgeClaim
from app.orchestration.state import ResearchFlowState
from app.services.knowledge_service import KnowledgeService, OllamaEmbeddingClient

TEST_DB_NAME = "researcher_layer04_test"
ADMIN_DB_URL = "postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/researcher"
TEST_DB_URL = (
    f"postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/{TEST_DB_NAME}"
)


class _DeterministicEmbedder:
    """Fast deterministic 16-dim embedder for isolated Qdrant integration tests."""

    model_name = "deterministic-test-embedder"
    dimensions = 16

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for txt in texts:
            vec = [0.0] * self.dimensions
            for idx, ch in enumerate(txt.lower().encode("utf-8")):
                vec[idx % self.dimensions] += (ch % 31) / 31.0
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
async def layer04_env() -> AsyncIterator[
    tuple[AsyncSession, RedisManager, AsyncQdrantClient, str, str]
]:
    await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")
    await _exec_admin_sql(f"CREATE DATABASE {TEST_DB_NAME}")

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    settings = Settings(env="test", database_url=TEST_DB_URL)
    engine = create_async_engine(TEST_DB_URL)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    redis_mgr = RedisManager(settings)
    qdrant = AsyncQdrantClient(url=settings.qdrant_url, check_compatibility=False)

    suffix = uuid.uuid4().hex[:8]
    chunks_col = f"test_chunks_{suffix}"
    knowledge_col = f"test_knowledge_{suffix}"

    await QdrantCollectionManager(
        qdrant,
        chunks_collection=chunks_col,
        knowledge_collection=knowledge_col,
    ).ensure_collections(16)

    async with session_factory() as db_session:
        try:
            yield db_session, redis_mgr, qdrant, chunks_col, knowledge_col
        finally:
            await db_session.rollback()

    await qdrant.delete_collection(chunks_col)
    await qdrant.delete_collection(knowledge_col)
    await qdrant.close()
    await redis_mgr.close()
    await engine.dispose()
    await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")


async def test_postgres_repositories_optimistic_lock_and_checkpoints(
    layer04_env: tuple[AsyncSession, RedisManager, AsyncQdrantClient, str, str],
) -> None:
    db_session, _, _, _, _ = layer04_env

    user_repo = UserRepository(db_session)
    ws_repo = WorkspaceRepository(db_session)
    res_repo = ResearchRepository(db_session)
    qual_repo = QualityRepository(db_session)

    u1 = await user_repo.create(
        email="owner1@example.com",
        full_name="Owner One",
        password_hash=hash_password("Password!123"),
    )
    ws1 = await ws_repo.create_workspace_with_owner(name="WS1", slug="ws-one", owner_id=u1.id)
    ws2 = await ws_repo.create_workspace_with_owner(name="WS2", slug="ws-two", owner_id=u1.id)

    req, sess = await res_repo.create_request_and_session(
        workspace_id=ws1.id,
        user_id=u1.id,
        title="Vector DB Study",
        prompt="Compare Qdrant vs pgvector",
    )
    assert req.status == "queued"
    assert sess.version == 1

    # Cross-workspace isolation
    assert await res_repo.get_session(sess.id, workspace_id=ws2.id) is None
    assert await res_repo.get_session(sess.id, workspace_id=ws1.id) is not None

    # Optimistic locking
    updated = await res_repo.transition_session_optimistic(
        sess.id,
        workspace_id=ws1.id,
        expected_status="queued",
        expected_version=1,
        new_status="awaiting_approval",
    )
    assert updated.version == 2
    with pytest.raises(ConflictError):
        await res_repo.transition_session_optimistic(
            sess.id,
            workspace_id=ws1.id,
            expected_status="queued",
            expected_version=1,
            new_status="completed",
        )

    # Agent/task/evaluation/report/approval/citation persistence
    agent_exec = await res_repo.record_agent_execution(
        session_id=sess.id,
        crew_name="research_crew",
        agent_name="web_search",
        llm_model="groq/llama-3.1-8b-instant",
    )
    task_exec = await res_repo.record_task_execution(
        agent_execution_id=agent_exec.id,
        session_id=sess.id,
        task_name="web_search_task",
    )
    await res_repo.finish_task_execution(task_exec, status="completed")
    await res_repo.finish_agent_execution(agent_exec, status="completed", iteration_count=2)

    eval_row = await qual_repo.save_evaluation(
        session_id=sess.id,
        iteration_number=1,
        grounding_score=0.9,
        completeness_score=0.85,
        consistency_score=0.95,
        overall_score=0.895,
        passed=True,
        fact_check_summary={"verified": 5, "contradicted": 0},
    )
    assert eval_row.passed is True

    report = await qual_repo.create_report_version(
        session_id=sess.id,
        workspace_id=ws1.id,
        title="Vector DB Study",
        executive_summary="Summary [C-001]",
        structured_payload={"sections": []},
        markdown_content="# Study\nSummary [C-001]",
    )
    approval = await qual_repo.record_approval_decision(
        session_id=sess.id,
        report_id=report.id,
        reviewer_id=u1.id,
        gate_type="report_approval",
        decision="approved",
        feedback="Looks solid.",
    )
    assert approval.decision == "approved"
    await qual_repo.add_citations(
        session_id=sess.id,
        citations=[
            {
                "citation_code": "C-001",
                "source_type": "web",
                "external_url": "https://qdrant.tech",
                "title": "Qdrant Docs",
                "excerpt": "Qdrant supports sparse IDF.",
            }
        ],
    )
    assert len(await qual_repo.list_session_citations(sess.id)) == 1
    await db_session.commit()

    # PostgresFlowPersistence checkpoint roundtrip
    pg_persistence = PostgresFlowPersistence(AsyncPGCheckpointBackend(TEST_DB_URL))
    flow_state = ResearchFlowState(id=str(sess.id), workspace_id=str(ws1.id), stage="evaluating")
    pg_persistence.save_state(str(sess.id), "run_quality_assurance", flow_state)
    loaded = pg_persistence.load_state(str(sess.id))
    assert loaded is not None
    assert loaded["stage"] == "evaluating"


async def test_redis_coordination_locks_and_event_bus(
    layer04_env: tuple[AsyncSession, RedisManager, AsyncQdrantClient, str, str],
) -> None:
    db_session, redis_mgr, _, _, _ = layer04_env
    coord = RedisCoordinator(redis_mgr.client)

    user_repo = UserRepository(db_session)
    ws_repo = WorkspaceRepository(db_session)
    res_repo = ResearchRepository(db_session)
    user = await user_repo.create(
        email="redis@example.com",
        full_name="Redis User",
        password_hash=hash_password("Password!123"),
    )
    ws = await ws_repo.create_workspace_with_owner(name="WSR", slug="ws-redis", owner_id=user.id)
    _, sess = await res_repo.create_request_and_session(
        workspace_id=ws.id,
        user_id=user.id,
        title="Redis Test",
        prompt="Test queue and events",
    )
    await db_session.commit()

    queue_name = f"test:queue:{uuid.uuid4().hex}"
    await coord.enqueue_job(queue_name, {"session_id": str(sess.id)})
    popped = await coord.dequeue_job(queue_name, timeout_seconds=1)
    assert popped == {"session_id": str(sess.id)}

    # Distributed lock exclusivity + owner-safe release
    assert await coord.acquire_session_lock(sess.id, "worker-A", ttl_seconds=30) is True
    assert await coord.acquire_session_lock(sess.id, "worker-B", ttl_seconds=30) is False
    assert await coord.release_session_lock(sess.id, "worker-B") is False
    assert await coord.renew_session_lock(sess.id, "worker-A", ttl_seconds=60) is True
    assert await coord.release_session_lock(sess.id, "worker-A") is True

    # Status snapshot & rate limiting
    await coord.set_status_snapshot(
        sess.id, stage="researching", active_agent="web_search", progress_pct=40
    )
    snap = await coord.get_status_snapshot(sess.id)
    assert snap["stage"] == "researching"
    assert snap["progress_pct"] == "40"

    rl_key = f"rl:test:{uuid.uuid4().hex}"
    assert await coord.check_rate_limit(rl_key, limit=2, window_seconds=30) is True
    assert await coord.check_rate_limit(rl_key, limit=2, window_seconds=30) is True
    assert await coord.check_rate_limit(rl_key, limit=2, window_seconds=30) is False

    # Pub/Sub + durable run_events
    bus = RunEventBus(redis_mgr.client)
    pubsub = redis_mgr.client.pubsub()
    await pubsub.subscribe(run_events_channel(sess.id))
    # Drain subscribe confirmation message
    await pubsub.get_message(timeout=1.0)

    seq = await bus.emit(
        session_id=sess.id,
        event_type="agent_progress",
        payload={"agent": "web_search"},
        db_session=db_session,
    )
    await db_session.commit()
    assert seq == 1

    msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2.0)
    assert msg is not None
    assert "agent_progress" in str(msg["data"])
    await pubsub.unsubscribe(run_events_channel(sess.id))
    await pubsub.aclose()


async def test_qdrant_knowledge_service_commit_isolation_and_delete(
    layer04_env: tuple[AsyncSession, RedisManager, AsyncQdrantClient, str, str],
) -> None:
    db_session, _, qdrant, _, knowledge_col = layer04_env

    user_repo = UserRepository(db_session)
    ws_repo = WorkspaceRepository(db_session)
    res_repo = ResearchRepository(db_session)
    user = await user_repo.create(
        email="know@example.com",
        full_name="Knowledge User",
        password_hash=hash_password("Password!123"),
    )
    ws_a = await ws_repo.create_workspace_with_owner(name="WSA", slug="ws-a", owner_id=user.id)
    ws_b = await ws_repo.create_workspace_with_owner(name="WSB", slug="ws-b", owner_id=user.id)
    _, sess = await res_repo.create_request_and_session(
        workspace_id=ws_a.id,
        user_id=user.id,
        title="Knowledge Commit",
        prompt="Store verified Qdrant facts",
    )

    vector_store = KnowledgeVectorStore(qdrant, collection_name=knowledge_col)
    svc = KnowledgeService(
        db_session=db_session,
        vector_store=vector_store,
        embedder=_DeterministicEmbedder(),
    )

    claims = [
        CandidateKnowledgeClaim(
            claim_text="Qdrant supports dense cosine and sparse IDF hybrid queries.",
            topic="vector-databases",
            supporting_citation_ids=["C-001"],
            confidence=0.92,
        )
    ]

    # Must reject commit before approval/finalizing
    with pytest.raises(ConflictError):
        await svc.commit_verified_claims(
            workspace_id=ws_a.id,
            session_id=sess.id,
            claims=claims,
        )

    await res_repo.transition_session_optimistic(
        sess.id,
        workspace_id=ws_a.id,
        expected_status="queued",
        expected_version=1,
        new_status="finalizing",
    )
    commit_res = await svc.commit_verified_claims(
        workspace_id=ws_a.id,
        session_id=sess.id,
        claims=claims,
    )
    await db_session.commit()
    assert commit_res.committed_count == 1
    entry_id = commit_res.entry_ids[0]

    # Workspace A finds the verified entry; Workspace B sees ZERO results
    hits_a = await svc.search_verified_knowledge(
        workspace_id=ws_a.id,
        query="Qdrant sparse IDF hybrid",
        min_score=0.1,
    )
    hits_b = await svc.search_verified_knowledge(
        workspace_id=ws_b.id,
        query="Qdrant sparse IDF hybrid",
        min_score=0.1,
    )
    assert len(hits_a) == 1
    assert hits_a[0].knowledge_id == entry_id
    assert hits_b == []

    # Update & soft-delete propagate cleanly to Qdrant
    await svc.delete_knowledge_entry(workspace_id=ws_a.id, knowledge_id=entry_id)
    await db_session.commit()
    hits_after_delete = await svc.search_verified_knowledge(
        workspace_id=ws_a.id,
        query="Qdrant sparse IDF hybrid",
        min_score=0.1,
    )
    assert hits_after_delete == []


async def test_live_ollama_embedding_client_768_dims() -> None:
    settings = Settings(env="test", ollama_embedding_model="nomic-embed-text")
    embedder = OllamaEmbeddingClient(settings)
    vecs = await embedder.embed_documents(["Autonomous AI research platform"])
    assert len(vecs) == 1
    assert len(vecs[0]) == 768
