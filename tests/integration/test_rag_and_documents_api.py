"""Integration tests for Layer 06 RAG ingestion worker, hybrid retrieval, and /documents API."""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from qdrant_client import AsyncQdrantClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.cache.coordination import INGESTION_QUEUE, RedisCoordinator
from app.cache.redis_client import RedisManager
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.db.repositories.document_repo import DocumentRepository
from app.db.repositories.research_repo import ResearchRepository
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.workspace_repo import WorkspaceRepository
from app.main import create_app
from app.memory.qdrant_collections import (
    DocumentChunkVectorStore,
    KnowledgeVectorStore,
    QdrantCollectionManager,
)
from app.rag.ingestion_worker import IngestionWorker
from app.rag.rag_service import RAGService, SessionRetrievalContext
from app.rag.storage import LocalVolumeStorage

TEST_DB_NAME = "researcher_layer06_test"
ADMIN_DB_URL = "postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/researcher"
TEST_DB_URL = (
    f"postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/{TEST_DB_NAME}"
)


class _SemanticTestEmbedder:
    """Deterministic 64-dim bag-of-trigrams embedder separating distinct topics cleanly."""

    model_name = "deterministic-l6-embedder"
    dimensions = 64

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for txt in texts:
            vec = [0.0] * self.dimensions
            lower = txt.lower()
            for i in range(max(1, len(lower) - 2)):
                gram = lower[i : i + 3]
                bucket = sum(ord(c) * (idx + 1) for idx, c in enumerate(gram)) % self.dimensions
                vec[bucket] += 1.0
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


def _make_pdf_bytes(pages: list[str]) -> bytes:
    pdf = pymupdf.open()
    for content in pages:
        page = pdf.new_page()
        page.insert_text((72, 72), content)
    data = pdf.tobytes()
    pdf.close()
    return data


@pytest.fixture
async def layer06_env(tmp_path) -> AsyncIterator[
    tuple[
        Settings,
        async_sessionmaker[AsyncSession],
        RedisManager,
        AsyncQdrantClient,
        str,
        str,
    ]
]:
    await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")
    await _exec_admin_sql(f"CREATE DATABASE {TEST_DB_NAME}")

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    chunks_col = f"test_l6_chunks_{uuid.uuid4().hex[:8]}"
    know_col = f"test_l6_knowledge_{uuid.uuid4().hex[:8]}"
    settings = Settings(
        env="test",
        database_url=TEST_DB_URL,
        redis_url="redis://localhost:6379/13",
        qdrant_url="http://localhost:6333",
        qdrant_chunks_collection=chunks_col,
        qdrant_knowledge_collection=know_col,
        ollama_embedding_dim=64,
        ensure_qdrant_on_startup=True,
        local_storage_dir=str(tmp_path / "uploads"),
        max_upload_size_mb=1,
        rag_min_score=0.35,
        rag_fallback_min_score=0.20,
    )

    engine = create_async_engine(TEST_DB_URL, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    redis_mgr = RedisManager(settings)
    await redis_mgr.client.flushdb()

    qdrant = AsyncQdrantClient(url=settings.qdrant_url, timeout=10.0, check_compatibility=False)
    await QdrantCollectionManager(
        qdrant,
        chunks_collection=chunks_col,
        knowledge_collection=know_col,
    ).ensure_collections(embedding_dim=64)

    try:
        yield settings, session_factory, redis_mgr, qdrant, chunks_col, know_col
    finally:
        await qdrant.delete_collection(chunks_col)
        await qdrant.delete_collection(know_col)
        await qdrant.close()
        await redis_mgr.client.flushdb()
        await redis_mgr.close()
        await engine.dispose()
        await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")


@pytest.mark.asyncio
async def test_documents_api_lifecycle_versioning_acl_rag_and_deletion(layer06_env) -> None:
    settings, session_factory, redis_mgr, qdrant, chunks_col, know_col = layer06_env
    embedder = _SemanticTestEmbedder()
    coord = RedisCoordinator(redis_mgr.client)
    storage = LocalVolumeStorage(settings.local_storage_dir)
    chunk_store = DocumentChunkVectorStore(qdrant, collection_name=chunks_col)
    know_store = KnowledgeVectorStore(qdrant, collection_name=know_col)

    async with session_factory() as db:
        u1 = await UserRepository(db).create(
            email="alice@layer06.local",
            password_hash=hash_password("SecretPass123!"),
            full_name="Alice",
            role="researcher",
        )
        u2 = await UserRepository(db).create(
            email="bob@layer06.local",
            password_hash=hash_password("SecretPass123!"),
            full_name="Bob",
            role="researcher",
        )
        ws_a = await WorkspaceRepository(db).create_workspace_with_owner(
            name="Workspace A", slug="ws-a-l6", owner_id=u1.id
        )
        await WorkspaceRepository(db).add_member(
            workspace_id=ws_a.id, user_id=u2.id, workspace_role="researcher"
        )
        _req_a, sess_a = await ResearchRepository(db).create_request_and_session(
            workspace_id=ws_a.id,
            user_id=u1.id,
            title="Layer 06 RAG Verification",
            prompt="Analyze RFC-7807 and Qdrant hybrid retrieval",
        )
        await db.commit()

    token_u1 = create_access_token(user_id=u1.id, role=u1.role, settings=settings)
    token_u2 = create_access_token(user_id=u2.id, role=u2.role, settings=settings)
    headers_u1 = {"Authorization": f"Bearer {token_u1}", "X-Workspace-Id": str(ws_a.id)}
    headers_u2 = {"Authorization": f"Bearer {token_u2}", "X-Workspace-Id": str(ws_a.id)}

    app = create_app(settings)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        AsyncClient(transport=transport, base_url="http://testserver") as client,
        app.router.lifespan_context(app),
    ):
            # 1. Invalid magic bytes -> 422
            bad_pdf = await client.post(
                "/api/v1/documents",
                headers=headers_u1,
                files={"file": ("fake.pdf", b"not a pdf header", "application/pdf")},
            )
            assert bad_pdf.status_code == 422

            # 2. Oversized file (> 1MB test cap) -> 413
            big_txt = await client.post(
                "/api/v1/documents",
                headers=headers_u1,
                files={"file": ("big.txt", b"x" * (1024 * 1024 + 10), "text/plain")},
            )
            assert big_txt.status_code == 413

            # 3. Upload v1 Markdown document -> 202 Accepted
            md_v1 = (
                b"# API Standards\n"
                b"RFC-7807 ProblemDetail defines standard HTTP error payloads in version one.\n\n"
                b"## Legacy Note\nOlder v1 threshold was 0.70.\n"
            )
            up_v1 = await client.post(
                "/api/v1/documents",
                headers=headers_u1,
                files={"file": ("api_guide.md", md_v1, "text/markdown")},
                data={"visibility": "workspace"},
            )
            assert up_v1.status_code == 202
            v1_body = up_v1.json()
            assert v1_body["deduplicated"] is False
            assert v1_body["version_number"] == 1
            v1_id = uuid.UUID(v1_body["id"])
            family_id = uuid.UUID(v1_body["document_family_id"])

            # 4. Exact duplicate SHA-256 -> 200 OK & deduplicated=True
            dup_resp = await client.post(
                "/api/v1/documents",
                headers=headers_u1,
                files={"file": ("api_guide.md", md_v1, "text/markdown")},
                data={"visibility": "workspace"},
            )
            assert dup_resp.status_code == 200
            assert dup_resp.json()["deduplicated"] is True
            assert dup_resp.json()["id"] == str(v1_id)

            # 5. Private document uploaded by Bob (u2)
            priv_pdf = _make_pdf_bytes(
                [
                    "Confidential Bob private roadmap regarding quantum compilers.",
                    "Additional private compiler milestones on page two.",
                ]
            )
            up_priv = await client.post(
                "/api/v1/documents",
                headers=headers_u2,
                files={"file": ("bob_private.pdf", priv_pdf, "application/pdf")},
                data={"visibility": "private"},
            )
            assert up_priv.status_code == 202
            priv_id = uuid.UUID(up_priv.json()["id"])

            # Alice cannot read Bob's private document -> 403
            forbidden_get = await client.get(f"/api/v1/documents/{priv_id}", headers=headers_u1)
            assert forbidden_get.status_code == 403

            # 6. Scanned empty PDF -> uploaded, then worker marks failed
            empty_pdf = _make_pdf_bytes([""])
            up_scan = await client.post(
                "/api/v1/documents",
                headers=headers_u1,
                files={"file": ("scan.pdf", empty_pdf, "application/pdf")},
            )
            assert up_scan.status_code == 202
            scan_id = uuid.UUID(up_scan.json()["id"])

            # Run IngestionWorker over queued jobs
            worker = IngestionWorker(
                session_factory=session_factory,
                settings=settings,
                storage=storage,
                chunk_store=chunk_store,
                embedder=embedder,
                redis_coordinator=coord,
            )
            assert await worker.run_once(timeout_seconds=1) is True  # v1 indexed
            assert await worker.run_once(timeout_seconds=1) is True  # priv_pdf indexed
            assert await worker.run_once(timeout_seconds=1) is False  # scan failed -> DLQ
            assert await coord.dequeue_job(INGESTION_QUEUE, timeout_seconds=1) is None

            scan_status = await client.get(f"/api/v1/documents/{scan_id}", headers=headers_u1)
            assert scan_status.status_code == 200
            assert scan_status.json()["status"] == "failed"
            assert "OCR is not enabled" in scan_status.json()["error_message"]

            # 7. Upload v2 of api_guide.md in same document_family_id -> supersedes v1
            md_v2 = (
                b"# API Standards\n"
                b"RFC-7807 ProblemDetail enforces unified correlation_id in version two.\n\n"
                b"## Updated Threshold\nCurrent v2 threshold is 0.80 with hybrid RRF.\n"
            )
            up_v2 = await client.post(
                "/api/v1/documents",
                headers=headers_u1,
                files={"file": ("api_guide_v2.md", md_v2, "text/markdown")},
                data={"visibility": "workspace", "document_family_id": str(family_id)},
            )
            assert up_v2.status_code == 202
            v2_id = uuid.UUID(up_v2.json()["id"])
            assert up_v2.json()["version_number"] == 2
            assert await worker.run_once(timeout_seconds=1) is True

            # Verify v1 marked is_latest=False in PostgreSQL
            async with session_factory() as db:
                v1_row = await DocumentRepository(db).get_document(v1_id, workspace_id=ws_a.id)
                assert v1_row is not None
                assert v1_row.is_latest is False

            # 8. RAGService retrieval: gets v2 (not v1), hides Bob's private doc from Alice,
            #    and exercises fallback ladder (knowledge + gap)
            rag = RAGService(
                settings=settings,
                chunk_store=chunk_store,
                embedder=embedder,
                knowledge_store=know_store,
            )
            async with session_factory() as db:
                res_alice = await rag.retrieve(
                    ctx=SessionRetrievalContext(
                        workspace_id=ws_a.id,
                        user_id=u1.id,
                        session_id=sess_a.id,
                    ),
                    query="RFC-7807 ProblemDetail correlation_id",
                    top_k=5,
                    db_session=db,
                )
                await db.commit()

            assert res_alice.status in {"ok", "low_confidence"}
            returned_doc_ids = {c.document_id for c in res_alice.context.chunks}
            assert str(v2_id) in returned_doc_ids
            assert str(v1_id) not in returned_doc_ids
            assert str(priv_id) not in returned_doc_ids
            assert 'citation_id="C-001"' in res_alice.context.formatted_context

            # Alice queries Bob's private topic -> cannot see priv_id -> falls back to gap
            res_priv_block = await rag.retrieve(
                ctx=SessionRetrievalContext(
                    workspace_id=ws_a.id,
                    user_id=u1.id,
                    attached_document_ids=(v2_id,),
                    allow_workspace_fallback=True,
                ),
                query="quantum compilers milestone",
                top_k=5,
            )
            assert all(c.document_id != str(priv_id) for c in res_priv_block.context.chunks)

            # Tier 3 knowledge fallback when document chunks miss
            k_vec = await embedder.embed_query("zero trust enclave attestation policy")
            await know_store.upsert_entry(
                knowledge_id=uuid.uuid4(),
                point_id=uuid.uuid4(),
                workspace_id=ws_a.id,
                dense_vector=k_vec,
                topic="Zero Trust",
                claim_text="Zero trust enclave attestation policy requires hardware root keys.",
                confidence_score=0.92,
            )
            res_know = await rag.retrieve(
                ctx=SessionRetrievalContext(
                    workspace_id=ws_a.id,
                    user_id=u1.id,
                    attached_document_ids=(v2_id,),
                ),
                query="zero trust enclave attestation policy",
                min_score=0.99,  # force chunk threshold miss to hit fallback
            )
            assert res_know.status == "knowledge_fallback"
            assert res_know.fallback_tier == 3
            assert len(res_know.knowledge_hits) == 1

            # Tier 5 explicit gap when nothing matches
            res_gap = await rag.retrieve(
                ctx=SessionRetrievalContext(
                    workspace_id=ws_a.id,
                    user_id=u1.id,
                    attached_document_ids=(v2_id,),
                ),
                query="xylophone photosynthesis mars colony",
                min_score=0.99,
            )
            assert res_gap.status == "no_relevant_evidence"
            assert res_gap.fallback_tier == 5
            assert res_gap.identified_gap is not None

            # 9. List documents shows only latest by default, hides Bob's private doc from Alice
            list_u1 = await client.get("/api/v1/documents", headers=headers_u1)
            assert list_u1.status_code == 200
            listed_ids = {item["id"] for item in list_u1.json()["items"]}
            assert str(v2_id) in listed_ids
            assert str(v1_id) not in listed_ids
            assert str(priv_id) not in listed_ids

            # 10. Delete document soft-deletes in Postgres, removes Qdrant vectors & blob
            del_u1 = await client.delete(f"/api/v1/documents/{v2_id}", headers=headers_u1)
            assert del_u1.status_code == 204
            get_deleted = await client.get(f"/api/v1/documents/{v2_id}", headers=headers_u1)
            assert get_deleted.status_code == 404
            pts, _ = await qdrant.scroll(collection_name=chunks_col, limit=20)
            assert all(str((p.payload or {}).get("document_id")) != str(v2_id) for p in pts)
