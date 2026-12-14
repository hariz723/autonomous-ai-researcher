"""Integration tests for Layer 05 in-process DB/Qdrant tools and live MCP servers."""

import asyncio
import base64
import contextlib
import socket
import uuid
from collections.abc import AsyncIterator

import httpx
import pymupdf
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qdrant_models
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.cache.coordination import INGESTION_QUEUE, RedisCoordinator
from app.cache.redis_client import RedisManager
from app.core.config import Settings
from app.core.security import hash_password
from app.db.models.document import RequestDocument
from app.db.repositories.quality_repo import QualityRepository
from app.db.repositories.research_repo import ResearchRepository
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.workspace_repo import WorkspaceRepository
from app.mcp_servers.client import MCPClientGateway
from app.mcp_servers.documents_server import (
    create_authenticated_documents_asgi,
    mint_document_access_token,
)
from app.mcp_servers.external_server import create_authenticated_external_asgi
from app.memory.qdrant_collections import KnowledgeVectorStore, QdrantCollectionManager
from app.orchestration.schemas import EvidenceItem, ReportSection, StructuredResearchReport
from app.tools.contracts import ToolSessionContext
from app.tools.in_process import (
    DocumentIngestionTool,
    PostgresReadOnlyQueryTool,
    QdrantRetrievalTool,
    ReportGenerationTool,
)

TEST_DB_NAME = "researcher_layer05_test"
ADMIN_DB_URL = "postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/researcher"
TEST_DB_URL = (
    f"postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/{TEST_DB_NAME}"
)


class _DeterministicEmbedder:
    """Fast 16-dim embedder for isolated Qdrant integration tests."""

    model_name = "deterministic-l5-embedder"
    dimensions = 16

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


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.asynccontextmanager
async def _run_uvicorn_asgi(app: object) -> AsyncIterator[str]:
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")  # type: ignore[arg-type]
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        server.should_exit = True
        await task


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
async def layer05_env(
    tmp_path,
) -> AsyncIterator[
    tuple[
        async_sessionmaker[AsyncSession],
        RedisManager,
        AsyncQdrantClient,
        Settings,
        str,
        str,
    ]
]:
    await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")
    await _exec_admin_sql(f"CREATE DATABASE {TEST_DB_NAME}")

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    engine = create_async_engine(TEST_DB_URL, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    settings = Settings(
        env="test",
        database_url=TEST_DB_URL,
        redis_url="redis://localhost:6379/14",
        qdrant_url="http://localhost:6333",
        local_storage_dir=str(tmp_path / "uploads"),
        mcp_internal_token="integration-internal-token-xyz",
        mcp_doc_token_secret="integration-doc-hmac-secret-xyz",
    )
    redis_mgr = RedisManager(settings)
    await redis_mgr.client.flushdb()

    qdrant = AsyncQdrantClient(url=settings.qdrant_url, timeout=10.0, check_compatibility=False)
    chunks_col = f"test_l5_chunks_{uuid.uuid4().hex[:8]}"
    know_col = f"test_l5_knowledge_{uuid.uuid4().hex[:8]}"
    col_mgr = QdrantCollectionManager(
        qdrant,
        chunks_collection=chunks_col,
        knowledge_collection=know_col,
    )
    await col_mgr.ensure_collections(embedding_dim=16)

    try:
        yield session_factory, redis_mgr, qdrant, settings, chunks_col, know_col
    finally:
        await qdrant.delete_collection(chunks_col)
        await qdrant.delete_collection(know_col)
        await qdrant.close()
        await redis_mgr.client.flushdb()
        await redis_mgr.close()
        await engine.dispose()
        await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")


@pytest.mark.asyncio
async def test_postgres_qdrant_and_ingestion_in_process_tools(layer05_env) -> None:
    session_factory, redis_mgr, qdrant, settings, chunks_col, know_col = layer05_env
    embedder = _DeterministicEmbedder()
    coord = RedisCoordinator(redis_mgr.client)

    async with session_factory() as db:
        u1 = await UserRepository(db).create(
            email="alice@layer05.local",
            password_hash=hash_password("SecretPass123!"),
            full_name="Alice",
        )
        u2 = await UserRepository(db).create(
            email="bob@layer05.local",
            password_hash=hash_password("SecretPass123!"),
            full_name="Bob",
        )
        ws_a = await WorkspaceRepository(db).create_workspace_with_owner(
            name="Workspace A", slug="workspace-a-l5", owner_id=u1.id
        )
        ws_b = await WorkspaceRepository(db).create_workspace_with_owner(
            name="Workspace B", slug="workspace-b-l5", owner_id=u2.id
        )
        req_a, sess_a = await ResearchRepository(db).create_request_and_session(
            workspace_id=ws_a.id,
            user_id=u1.id,
            title="Layer 05 Security Audit",
            prompt="Verify multi-tenant isolation",
        )
        _req_b, sess_b = await ResearchRepository(db).create_request_and_session(
            workspace_id=ws_b.id,
            user_id=u2.id,
            title="Secret Workspace B Research",
            prompt="Confidential B",
        )
        await QualityRepository(db).create_report_version(
            session_id=sess_b.id,
            workspace_id=ws_b.id,
            title="Workspace B Confidential Report",
            executive_summary="Private",
            structured_payload={},
            markdown_content="# B",
        )
        await db.commit()

    ctx_a = ToolSessionContext(
        workspace_id=ws_a.id,
        user_id=u1.id,
        session_id=sess_a.id,
        correlation_id="corr-l5-int",
        agent_name="research_agent",
    )

    # 1. Ingest genuine PDF via DocumentIngestionTool
    pdf = pymupdf.open()
    p1 = pdf.new_page()
    p1.insert_text((72, 72), "Hybrid Qdrant retrieval benchmarks on Workspace A.")
    pdf_bytes = pdf.tobytes()
    pdf.close()

    ingest_tool = DocumentIngestionTool(
        context=ctx_a,
        session_factory=session_factory,
        settings=settings,
        redis_coordinator=coord,
    )
    ingest_res = await ingest_tool.arun(
        filename="benchmarks.pdf",
        mime_type="application/pdf",
        content_base64=base64.b64encode(pdf_bytes).decode("ascii"),
    )
    assert ingest_res.ok is True
    assert ingest_res.data["deduplicated"] is False
    assert ingest_res.data["enqueued"] is True
    doc_a_id = uuid.UUID(ingest_res.data["document_id"])

    # Duplicate upload deduplicates cleanly
    dup_res = await ingest_tool.arun(
        filename="benchmarks.pdf",
        mime_type="application/pdf",
        content_base64=base64.b64encode(pdf_bytes).decode("ascii"),
    )
    assert dup_res.ok is True
    assert dup_res.data["deduplicated"] is True
    assert dup_res.data["document_id"] == str(doc_a_id)

    queued_job = await coord.dequeue_job(INGESTION_QUEUE, timeout_seconds=1)
    assert queued_job is not None
    assert queued_job["document_id"] == str(doc_a_id)

    # Attach doc_a_id to request A
    async with session_factory() as db:
        db.add(RequestDocument(request_id=req_a.id, document_id=doc_a_id))
        await db.commit()

    # 2. PostgresReadOnlyQueryTool verifies workspace isolation & READ ONLY metadata
    pg_tool = PostgresReadOnlyQueryTool(context=ctx_a, session_factory=session_factory)
    attached = await pg_tool.arun(query_name="list_attached_documents")
    assert attached.ok is True
    assert attached.data["count"] == 1
    assert attached.data["rows"][0]["filename"] == "benchmarks.pdf"

    reports = await pg_tool.arun(query_name="list_prior_workspace_reports")
    assert reports.ok is True
    assert reports.data["count"] == 0  # Workspace B's report is strictly isolated!

    # ReportGenerationTool persists report version scoped to Workspace A
    ev = EvidenceItem(
        citation_id="C-001",
        source_type="document",
        source_ref=str(doc_a_id),
        title="benchmarks.pdf",
        excerpt="Hybrid Qdrant retrieval benchmarks.",
        location="page 1",
    )
    rep_tool = ReportGenerationTool(context=ctx_a, session_factory=session_factory)
    rep_res = await rep_tool.arun(
        report=StructuredResearchReport(
            title="Workspace A Findings",
            executive_summary="Validated findings [C-001].",
            methodology="Qdrant benchmark audit.",
            sections=[
                ReportSection(
                    section_id="s1",
                    title="Benchmarks",
                    markdown_body="Confirmed isolation [C-001].",
                    citation_ids=["C-001"],
                )
            ],
            citations=[ev],
        ),
        output_format="markdown",
        persist_version=True,
    )
    assert rep_res.ok is True
    assert rep_res.data["report_version"] == 1

    # 3. QdrantRetrievalTool enforces workspace_id + visibility + is_latest
    vec = await embedder.embed_query("Qdrant hybrid retrieval benchmark")
    await qdrant.upsert(
        collection_name=chunks_col,
        points=[
            qdrant_models.PointStruct(
                id=str(uuid.uuid4()),
                vector={"dense": vec},
                payload={
                    "workspace_id": str(ws_a.id),
                    "owner_id": str(u1.id),
                    "visibility": "workspace",
                    "document_id": str(doc_a_id),
                    "is_latest": True,
                    "filename": "benchmarks.pdf",
                    "page_number": 1,
                    "text": "Workspace A public benchmark text.",
                },
            ),
            qdrant_models.PointStruct(
                id=str(uuid.uuid4()),
                vector={"dense": vec},
                payload={
                    "workspace_id": str(ws_a.id),
                    "owner_id": str(u2.id),
                    "visibility": "private",
                    "document_id": str(uuid.uuid4()),
                    "is_latest": True,
                    "filename": "bob_private.pdf",
                    "page_number": 1,
                    "text": "Bob private file inside workspace A.",
                },
            ),
            qdrant_models.PointStruct(
                id=str(uuid.uuid4()),
                vector={"dense": vec},
                payload={
                    "workspace_id": str(ws_b.id),
                    "owner_id": str(u2.id),
                    "visibility": "workspace",
                    "document_id": str(uuid.uuid4()),
                    "is_latest": True,
                    "filename": "ws_b_secret.pdf",
                    "page_number": 1,
                    "text": "Workspace B secret document.",
                },
            ),
        ],
    )

    k_store = KnowledgeVectorStore(qdrant, collection_name=know_col)
    await k_store.upsert_entry(
        knowledge_id=uuid.uuid4(),
        point_id=uuid.uuid4(),
        workspace_id=ws_a.id,
        dense_vector=vec,
        topic="RAG Architecture",
        claim_text="Tenant filter predicates isolate multi-tenant Qdrant collections.",
        confidence_score=0.95,
    )

    qdrant_tool = QdrantRetrievalTool(
        context=ctx_a,
        qdrant_client=qdrant,
        embedder=embedder,
        chunks_collection=chunks_col,
        knowledge_collection=know_col,
    )
    chunk_hits = await qdrant_tool.arun(
        query="Qdrant hybrid retrieval benchmark",
        collection="document_chunks",
        min_score=0.0,
    )
    assert chunk_hits.ok is True
    assert chunk_hits.untrusted_content is True
    filenames = [m["filename"] for m in chunk_hits.data["matches"]]
    assert filenames == ["benchmarks.pdf"]

    know_hits = await qdrant_tool.arun(
        query="Qdrant hybrid retrieval benchmark",
        collection="knowledge_entries",
        min_score=0.0,
    )
    assert know_hits.ok is True
    assert know_hits.untrusted_content is False
    assert len(know_hits.data["matches"]) == 1


@pytest.mark.asyncio
async def test_live_mcp_streamable_http_and_stdio_roundtrips(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    settings = Settings(
        env="test",
        local_storage_dir=str(tmp_path),
        mcp_internal_token="live-mcp-token-987654",
        mcp_doc_token_secret="live-doc-hmac-secret-987654",
    )
    gateway = MCPClientGateway(settings)

    # 1. Live Streamable HTTP External MCP server with MockTransport upstream
    async def _ext_router(request: httpx.Request) -> httpx.Response:
        if "en.wikipedia.org" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "query": {
                        "search": [
                            {"title": "Model Context Protocol", "snippet": "Open standard."}
                        ]
                    }
                },
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=(
                "<html><title>MCP Spec</title>"
                "<body><main><p>MCP Streamable HTTP works.</p></main></body></html>"
            ),
        )

    ext_asgi = create_authenticated_external_asgi(
        settings,
        transport=httpx.MockTransport(_ext_router),
    )
    async with _run_uvicorn_asgi(ext_asgi) as ext_url:
        # Unauthenticated request must receive 401
        async with httpx.AsyncClient() as raw_client:
            unauth = await raw_client.post(
                ext_url,
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            assert unauth.status_code == 401

        search_res = await gateway.call_http_tool(
            ext_url,
            "web_search",
            {"query": "MCP", "max_results": 3, "provider": "wikipedia"},
        )
        assert search_res.ok is True
        assert search_res.data["results"][0]["title"] == "Model Context Protocol"

        ext_res = await gateway.call_http_tool(
            ext_url,
            "extract_url_content",
            {"url": "https://modelcontextprotocol.io/spec"},
        )
        assert ext_res.ok is True
        assert "MCP Streamable HTTP works." in ext_res.data["content"]

    # 2. Live Streamable HTTP Documents MCP server reading a real PDF
    ws_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    storage_key = f"{ws_id}/{doc_id}_brief.pdf"
    pdf_dest = tmp_path / storage_key
    pdf_dest.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Live MCP PDF Extraction Confirmed.")
    doc.save(str(pdf_dest))
    doc.close()

    doc_token = mint_document_access_token(
        document_id=doc_id,
        workspace_id=ws_id,
        storage_key=storage_key,
        secret=settings.mcp_doc_token_secret.get_secret_value(),
    )
    docs_asgi = create_authenticated_documents_asgi(settings)
    async with _run_uvicorn_asgi(docs_asgi) as docs_url:
        pdf_res = await gateway.call_http_tool(
            docs_url,
            "read_pdf_content",
            {
                "document_id": str(doc_id),
                "start_page": 1,
                "end_page": 1,
                "access_token": doc_token,
            },
        )
        assert pdf_res.ok is True
        assert "Live MCP PDF Extraction Confirmed." in pdf_res.data["pages"][0]["text"]

    # 3. Live stdio Python Sandbox MCP subprocess roundtrip
    stdio_ok = await gateway.call_stdio_tool(
        "app.mcp_servers.sandbox_server",
        "run_python_analysis",
        {
            "code": (
                "import math\n"
                "result = {'sqrt_144': math.isqrt(144), 'items': len(dataset['x'])}"
            ),
            "dataset_json": '{"x": [1, 2, 3, 4]}',
        },
    )
    assert stdio_ok.ok is True
    assert stdio_ok.data["result"] == {"sqrt_144": 12, "items": 4}

    stdio_blocked = await gateway.call_stdio_tool(
        "app.mcp_servers.sandbox_server",
        "run_python_analysis",
        {
            "code": "import os\nresult = os.getcwd()",
            "dataset_json": "{}",
        },
    )
    assert stdio_blocked.ok is False
    assert stdio_blocked.error.code == "SANDBOX_VIOLATION"
