"""Unit tests for RAGService 5-tier fallback, IngestionWorker, and /documents FastAPI routes."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import (
    WorkspaceContext,
    get_current_user,
    get_document_service,
    get_workspace_context,
)
from app.core.config import Settings
from app.db.models.user import User, Workspace
from app.main import create_app
from app.memory.qdrant_collections import DocumentChunkHit, KnowledgeHit
from app.rag.ingestion_worker import IngestionWorker
from app.rag.rag_service import RAGService, SessionRetrievalContext
from app.rag.storage import LocalVolumeStorage
from app.schemas.document import DocumentResponse, PaginatedDocumentsResponse
from app.services.document_service import DocumentService


class _FakeEmbedder:
    model_name = "fake-embed"
    dimensions = 64

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[0.1] * self.dimensions for _ in texts]

    async def embed_query(self, text: str) -> list[float]:
        return [0.1] * self.dimensions


class _FakeChunkStore:
    def __init__(self) -> None:
        self.attached_hits: list[DocumentChunkHit] = []
        self.workspace_hits: list[DocumentChunkHit] = []
        self.upserted_count = 0
        self.latest_updates: list[tuple[uuid.UUID, bool]] = []
        self.deleted_docs: list[uuid.UUID] = []

    async def hybrid_search(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        dense_query: list[float],
        sparse_query: Any = None,
        limit: int = 30,
        min_score: float | None = None,
        only_latest: bool = True,
        attached_document_ids: Any = None,
        pinned_document_ids: Any = None,
    ) -> list[DocumentChunkHit]:
        if attached_document_ids:
            return list(self.attached_hits)
        return list(self.workspace_hits)

    async def fetch_neighbors(self, **kwargs: Any) -> dict[tuple[str, int], DocumentChunkHit]:
        return {}

    async def upsert_chunks(self, *, chunks: Any, dense_vectors: Any, sparse_vectors: Any) -> int:
        self.upserted_count += len(chunks)
        return len(chunks)

    async def set_document_latest(
        self, *, document_id: uuid.UUID, workspace_id: uuid.UUID, is_latest: bool
    ) -> None:
        self.latest_updates.append((document_id, is_latest))

    async def delete_document_vectors(
        self, *, document_id: uuid.UUID, workspace_id: uuid.UUID
    ) -> None:
        self.deleted_docs.append(document_id)


class _FakeKnowledgeStore:
    def __init__(self, hits: list[KnowledgeHit] | None = None) -> None:
        self.hits = hits or []

    async def search(self, **kwargs: Any) -> list[KnowledgeHit]:
        return list(self.hits)


@pytest.mark.asyncio
async def test_rag_service_five_tier_fallback_ladder() -> None:
    ws_id = uuid.uuid4()
    user_id = uuid.uuid4()
    doc_a = uuid.uuid4()
    doc_b = uuid.uuid4()
    now_iso = datetime.now(UTC).isoformat()

    chunk_store = _FakeChunkStore()
    know_store = _FakeKnowledgeStore()
    settings = Settings(env="test", rag_min_score=0.35, rag_fallback_min_score=0.20)
    rag = RAGService(
        settings=settings,
        chunk_store=chunk_store,  # type: ignore[arg-type]
        embedder=_FakeEmbedder(),
        knowledge_store=know_store,  # type: ignore[arg-type]
    )

    # Tier 0: primary hit passes >= 0.35
    chunk_store.attached_hits = [
        DocumentChunkHit(
            point_id="p1",
            document_id=str(doc_a),
            document_family_id=str(doc_a),
            version_number=1,
            is_latest=True,
            source_title="primary.md",
            chunk_index=0,
            page_number=1,
            section_heading="Intro",
            content_hash="h1",
            text="Qdrant hybrid search uses RRF fusion.",
            score=0.90,
            ingested_at=now_iso,
        )
    ]
    ctx = SessionRetrievalContext(
        workspace_id=ws_id,
        user_id=user_id,
        attached_document_ids=(doc_a,),
        allow_workspace_fallback=True,
    )
    res0 = await rag.retrieve(ctx=ctx, query="Qdrant hybrid search RRF")
    assert res0.status == "ok"
    assert res0.fallback_tier == 0
    assert res0.low_confidence is False
    payload = res0.to_tool_payload()
    assert payload["matches"][0]["citation_id"] == "C-001"

    # Tier 2: attached returns empty, workspace fallback returns match
    chunk_store.attached_hits = []
    chunk_store.workspace_hits = [
        DocumentChunkHit(
            point_id="p2",
            document_id=str(doc_b),
            document_family_id=str(doc_b),
            version_number=1,
            is_latest=True,
            source_title="workspace_lib.md",
            chunk_index=0,
            page_number=2,
            section_heading="Library",
            content_hash="h2",
            text="Workspace library contains Qdrant guidance.",
            score=0.80,
            ingested_at=now_iso,
        )
    ]
    res2 = await rag.retrieve(ctx=ctx, query="Qdrant guidance")
    assert res2.status == "workspace_fallback"
    assert res2.fallback_tier == 2
    assert res2.low_confidence is True

    # Tier 3: both chunk tiers empty, knowledge store returns hit
    chunk_store.workspace_hits = []
    know_store.hits = [
        KnowledgeHit(
            knowledge_id=uuid.uuid4(),
            point_id="k1",
            topic="Qdrant",
            claim_text="Qdrant supports tenant-filtered RRF.",
            similarity_score=0.82,
            confidence_score=0.95,
            composite_score=0.87,
            source_session_id=None,
            source_refs=["C-001"],
            verified_at=now_iso,
        )
    ]
    res3 = await rag.retrieve(ctx=ctx, query="Qdrant tenant filter")
    assert res3.status == "knowledge_fallback"
    assert res3.fallback_tier == 3

    # Tier 5: nothing anywhere -> explicit evidence gap
    know_store.hits = []
    res5 = await rag.retrieve(ctx=ctx, query="nonexistent topic xyz")
    assert res5.status == "no_relevant_evidence"
    assert res5.fallback_tier == 5
    assert "read_pdf_content" in res5.escalation_hints
    assert res5.identified_gap is not None


@pytest.mark.asyncio
async def test_ingestion_worker_processes_pdf_and_handles_scanned_pdf(
    tmp_path, monkeypatch
) -> None:
    ws_id = uuid.uuid4()
    user_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    family_id = uuid.uuid4()
    storage = LocalVolumeStorage(tmp_path)
    storage_key = f"{ws_id}/{doc_id}_guide.pdf"

    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text(
        (72, 72),
        "Detailed architecture notes on autonomous research and hybrid Qdrant indexing.",
    )
    storage.save_bytes(storage_key, pdf.tobytes())
    pdf.close()

    doc_record = SimpleNamespace(
        id=doc_id,
        workspace_id=ws_id,
        uploaded_by=user_id,
        document_family_id=family_id,
        version_number=2,
        is_latest=True,
        visibility="workspace",
        filename="guide.pdf",
        mime_type="application/pdf",
        storage_key=storage_key,
        status="uploaded",
        chunk_count=0,
        error_message=None,
    )
    old_id = uuid.uuid4()

    class _FakeRepo:
        def __init__(self, _db: Any) -> None:
            pass

        async def get_document(self, d_id: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            return doc_record if d_id == doc_id else None

        async def update_ingestion_status(
            self,
            d_id: uuid.UUID,
            *,
            workspace_id: uuid.UUID,
            status: str,
            chunk_count: int | None = None,
            error_message: str | None = None,
        ) -> Any:
            doc_record.status = status
            if chunk_count is not None:
                doc_record.chunk_count = chunk_count
            doc_record.error_message = error_message
            return doc_record

        async def mark_family_previous_not_latest(self, **kwargs: Any) -> list[uuid.UUID]:
            return [old_id]

    class _FakeSession:
        async def __aenter__(self) -> "_FakeSession":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def commit(self) -> None:
            return None

    monkeypatch.setattr("app.rag.ingestion_worker.DocumentRepository", _FakeRepo)
    chunk_store = _FakeChunkStore()
    worker = IngestionWorker(
        session_factory=lambda: _FakeSession(),
        settings=Settings(env="test", ollama_embedding_dim=64),
        storage=storage,
        chunk_store=chunk_store,  # type: ignore[arg-type]
        embedder=_FakeEmbedder(),
    )

    ok = await worker.process_document(document_id=doc_id, workspace_id=ws_id)
    assert ok is True
    assert doc_record.status == "indexed"
    assert doc_record.chunk_count >= 1
    assert chunk_store.upserted_count >= 1
    assert chunk_store.latest_updates == [(old_id, False)]

    # Empty scanned PDF fails cleanly
    empty_pdf = pymupdf.open()
    empty_pdf.new_page()
    storage.save_bytes(storage_key, empty_pdf.tobytes())
    empty_pdf.close()

    ok_empty = await worker.process_document(document_id=doc_id, workspace_id=ws_id)
    assert ok_empty is False
    assert doc_record.status == "failed"
    assert "OCR is not enabled" in str(doc_record.error_message)


@pytest.mark.asyncio
async def test_documents_router_endpoints_and_acl(tmp_path, monkeypatch) -> None:
    ws_id = uuid.uuid4()
    alice_id = uuid.uuid4()
    bob_id = uuid.uuid4()
    alice = User(
        id=alice_id,
        email="alice@test.local",
        full_name="Alice",
        password_hash="hash",
        role="researcher",
        is_active=True,
    )
    workspace = Workspace(id=ws_id, name="Test WS", slug="test-ws", owner_id=alice_id)
    docs_db: dict[uuid.UUID, Any] = {}
    enqueued_jobs: list[dict[str, Any]] = []

    class _FakeDocRepo:
        def __init__(self, _db: Any) -> None:
            pass

        async def find_active_by_hash(
            self, *, workspace_id: uuid.UUID, sha256_hash: str, visibility: str, owner_id: uuid.UUID
        ) -> Any:
            for d in docs_db.values():
                if (
                    d.workspace_id == workspace_id
                    and d.sha256_hash == sha256_hash
                    and d.visibility == visibility
                    and d.deleted_at is None
                ):
                    return d
            return None

        async def create_document(self, **kwargs: Any) -> Any:
            now = datetime.now(UTC)
            row = SimpleNamespace(
                id=kwargs["document_id"],
                workspace_id=kwargs["workspace_id"],
                uploaded_by=kwargs["uploaded_by"],
                document_family_id=kwargs["document_family_id"],
                version_number=kwargs["version_number"],
                is_latest=kwargs["is_latest"],
                visibility=kwargs["visibility"],
                filename=kwargs["filename"],
                mime_type=kwargs["mime_type"],
                sha256_hash=kwargs["sha256_hash"],
                storage_key=kwargs["storage_key"],
                file_size_bytes=kwargs["file_size_bytes"],
                status=kwargs["status"],
                chunk_count=0,
                error_message=None,
                deleted_at=None,
                created_at=now,
                updated_at=now,
            )
            docs_db[row.id] = row
            return row

        async def get_document(self, document_id: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            d = docs_db.get(document_id)
            if d and d.workspace_id == workspace_id and d.deleted_at is None:
                return d
            return None

        async def list_documents(self, **kwargs: Any) -> tuple[list[Any], int]:
            rows = [d for d in docs_db.values() if d.deleted_at is None]
            return rows, len(rows)

        async def soft_delete(self, document_id: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            d = await self.get_document(document_id, workspace_id=workspace_id)
            if d:
                d.deleted_at = datetime.now(UTC)
            return d

    class _FakeDB:
        async def commit(self) -> None:
            return None

    class _FakeRedisCoord:
        async def enqueue_job(self, queue_name: str, payload: dict[str, Any]) -> None:
            enqueued_jobs.append(payload)

    monkeypatch.setattr("app.services.document_service.DocumentRepository", _FakeDocRepo)
    settings = Settings(env="test", local_storage_dir=str(tmp_path), max_upload_size_mb=1)
    chunk_store = _FakeChunkStore()
    storage = LocalVolumeStorage(tmp_path)
    doc_service = DocumentService(
        db_session=_FakeDB(),  # type: ignore[arg-type]
        settings=settings,
        storage=storage,
        chunk_store=chunk_store,  # type: ignore[arg-type]
        redis_coordinator=_FakeRedisCoord(),  # type: ignore[arg-type]
    )

    app = create_app(settings)
    current_actor = {"user": alice}

    async def _fake_ws_ctx() -> WorkspaceContext:
        return WorkspaceContext(
            user=current_actor["user"],
            workspace=workspace,
            workspace_role="member",
        )

    app.dependency_overrides[get_current_user] = lambda: current_actor["user"]
    app.dependency_overrides[get_workspace_context] = _fake_ws_ctx
    app.dependency_overrides[get_document_service] = lambda: doc_service

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Bad family UUID -> 422
        r_bad_uuid = await client.post(
            "/api/v1/documents",
            files={"file": ("doc.txt", b"hello world content long enough", "text/plain")},
            data={"document_family_id": "not-a-uuid"},
        )
        assert r_bad_uuid.status_code == 422

        # Valid private upload -> 202
        md_bytes = b"# Notes\nPrivate research document text."
        r_up = await client.post(
            "/api/v1/documents",
            files={"file": ("notes.md", md_bytes, "text/markdown")},
            data={"visibility": "private"},
        )
        assert r_up.status_code == 202
        doc_resp = DocumentResponse.model_validate(r_up.json())
        assert doc_resp.deduplicated is False
        assert len(enqueued_jobs) == 1

        # Exact duplicate -> 200
        r_dup = await client.post(
            "/api/v1/documents",
            files={"file": ("notes.md", md_bytes, "text/markdown")},
            data={"visibility": "private"},
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["deduplicated"] is True

        # List -> 200
        r_list = await client.get("/api/v1/documents")
        assert r_list.status_code == 200
        assert PaginatedDocumentsResponse.model_validate(r_list.json()).total == 1

        # Switch user to Bob -> cannot read or delete Alice's private doc (403)
        current_actor["user"] = User(
            id=bob_id,
            email="bob@test.local",
            full_name="Bob",
            password_hash="hash",
            role="researcher",
            is_active=True,
        )
        assert (await client.get(f"/api/v1/documents/{doc_resp.id}")).status_code == 403
        assert (await client.delete(f"/api/v1/documents/{doc_resp.id}")).status_code == 403

        # Switch back to Alice -> delete succeeds (204) and cleans Qdrant vectors
        current_actor["user"] = alice
        assert (await client.delete(f"/api/v1/documents/{doc_resp.id}")).status_code == 204
        assert doc_resp.id in chunk_store.deleted_docs
