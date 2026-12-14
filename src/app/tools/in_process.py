"""Server-bound in-process CrewAI tools (DB, Qdrant, ingestion, citations, reports)."""

import asyncio
import base64
import json
import re
import time
import uuid
from collections.abc import Callable, Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from typing import Any, Literal

from crewai.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field
from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qdrant_models
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cache.coordination import INGESTION_QUEUE, RedisCoordinator
from app.core.config import Settings
from app.db.models.document import Document, RequestDocument
from app.db.models.quality import ResearchReport, SourceCitation
from app.db.models.research import ResearchRequest, ResearchSession
from app.db.repositories.quality_repo import QualityRepository
from app.memory.qdrant_collections import KnowledgeVectorStore
from app.orchestration.schemas import EvidenceItem, StructuredResearchReport
from app.services.knowledge_service import EmbeddingProvider
from app.tools.contracts import (
    ToolExecutionError,
    ToolResult,
    ToolSessionContext,
    execute_with_retry_and_telemetry,
)
from app.tools.sanitizer import sanitize_untrusted_text

SessionFactory = async_sessionmaker[AsyncSession] | Callable[[], Any]

_CITATION_BRACKET_RE = re.compile(r"\[(C-[A-Za-z0-9_-]+)\]")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ALLOWED_UPLOAD_MIMES: dict[str, tuple[str, ...]] = {
    "application/pdf": (".pdf",),
    "text/plain": (".txt", ".log", ".csv"),
    "text/markdown": (".md", ".markdown"),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (".docx",),
}
_MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB


def _run_coro_sync[T](coro_factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """Execute a coroutine factory from synchronous CrewAI BaseTool._run safely."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro_factory())).result()


def _tokenize_grounding_terms(text_value: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]{3,}", text_value.lower())
        if tok not in {"the", "and", "for", "with", "that", "this", "from", "are", "was", "were"}
    }


def _detect_mime_from_extension(filename: str) -> str | None:
    lower = filename.lower()
    for mime, exts in _ALLOWED_UPLOAD_MIMES.items():
        if any(lower.endswith(ext) for ext in exts):
            return mime
    return None


def _validate_file_magic(raw_bytes: bytes, mime_type: str) -> None:
    if mime_type == "application/pdf":
        if not raw_bytes.startswith(b"%PDF-"):
            raise ToolExecutionError(
                "VALIDATION_ERROR",
                "Invalid PDF header signature (%PDF- missing).",
            )
    elif mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        if not raw_bytes.startswith(b"PK\x03\x04"):
            raise ToolExecutionError(
                "VALIDATION_ERROR",
                "Invalid DOCX container header signature (ZIP PK header missing).",
            )
    elif mime_type in {"text/plain", "text/markdown"}:
        try:
            raw_bytes[:8192].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ToolExecutionError(
                "VALIDATION_ERROR",
                "Text/Markdown file is not valid UTF-8.",
            ) from exc


# ---------------------------------------------------------------------------
# 1. PostgresReadOnlyQueryTool
# ---------------------------------------------------------------------------

PostgresQueryName = Literal[
    "list_attached_documents",
    "get_document_metadata",
    "list_session_citations",
    "get_research_request_summary",
    "list_prior_workspace_reports",
]


class PostgresQueryInput(BaseModel):
    """Strict enumerated read-only PostgreSQL query input (never accepts raw SQL)."""

    model_config = ConfigDict(extra="forbid")

    query_name: PostgresQueryName
    document_id: str | None = None
    limit: int = Field(default=20, ge=1, le=50)


class PostgresReadOnlyQueryTool(BaseTool):
    """Tenant-scoped read-only PostgreSQL query tool over safe predefined queries."""

    name: str = "query_workspace_postgres"
    description: str = (
        "Run predefined read-only workspace metadata queries "
        "(documents, session citations, request summary, prior reports)."
    )
    args_schema: type[BaseModel] = PostgresQueryInput

    def __init__(
        self,
        *,
        context: ToolSessionContext,
        session_factory: SessionFactory,
        audit_sink: list[dict[str, Any]] | None = None,
    ) -> None:
        fields = type(self).model_fields
        super().__init__(name=fields["name"].default, description=fields["description"].default)
        self._context = context
        self._session_factory = session_factory
        self._audit_sink = audit_sink

    async def arun(
        self,
        *,
        query_name: PostgresQueryName,
        document_id: str | None = None,
        limit: int = 20,
    ) -> ToolResult:
        """Execute a strictly scoped read-only transaction with 3000ms statement_timeout."""
        parsed = PostgresQueryInput(
            query_name=query_name,
            document_id=document_id,
            limit=limit,
        )

        async def _op() -> ToolResult:
            async with self._session_factory() as db, db.begin():
                await db.execute(text("SET LOCAL TRANSACTION READ ONLY"))
                await db.execute(text("SET LOCAL statement_timeout = '3000ms'"))
                rows = await self._execute_named_query(db, parsed)
            return ToolResult(
                ok=True,
                tool_name=self.name,
                data={"query_name": parsed.query_name, "rows": rows, "count": len(rows)},
                untrusted_content=False,
            )

        return await execute_with_retry_and_telemetry(
            tool_name=self.name,
            transport="in_process",
            timeout_seconds=5.0,
            max_retries=1,
            args=parsed.model_dump(),
            operation=_op,
            correlation_id=self._context.correlation_id,
            workspace_id=self._context.workspace_id,
            session_id=self._context.session_id,
            agent_name=self._context.agent_name,
            audit_sink=self._audit_sink,
        )

    async def _execute_named_query(
        self,
        db: AsyncSession,
        params: PostgresQueryInput,
    ) -> list[dict[str, Any]]:
        ws_id = self._context.workspace_id
        if params.query_name == "list_attached_documents":
            stmt = (
                select(Document)
                .join(ResearchSession, ResearchSession.id == self._context.session_id)
                .join(
                    RequestDocument,
                    (RequestDocument.request_id == ResearchSession.request_id)
                    & (RequestDocument.document_id == Document.id),
                )
                .where(
                    Document.workspace_id == ws_id,
                    Document.deleted_at.is_(None),
                )
                .limit(params.limit)
            )
            docs = list((await db.execute(stmt)).scalars().all())
            if not docs and self._context.attached_document_ids:
                fallback_stmt = (
                    select(Document)
                    .where(
                        Document.workspace_id == ws_id,
                        Document.deleted_at.is_(None),
                        Document.id.in_(self._context.attached_document_ids),
                    )
                    .limit(params.limit)
                )
                docs = list((await db.execute(fallback_stmt)).scalars().all())
            return [
                {
                    "document_id": str(d.id),
                    "filename": d.filename,
                    "mime_type": d.mime_type,
                    "status": d.status,
                    "visibility": d.visibility,
                    "chunk_count": d.chunk_count,
                    "version_number": d.version_number,
                }
                for d in docs
            ]

        if params.query_name == "get_document_metadata":
            if not params.document_id:
                raise ToolExecutionError(
                    "VALIDATION_ERROR",
                    "document_id is required for get_document_metadata.",
                )
            try:
                doc_uuid = uuid.UUID(params.document_id)
            except ValueError as exc:
                raise ToolExecutionError("VALIDATION_ERROR", "Invalid document_id UUID.") from exc

            doc_stmt = select(Document).where(
                Document.id == doc_uuid,
                Document.workspace_id == ws_id,
                Document.deleted_at.is_(None),
            )
            doc = (await db.execute(doc_stmt)).scalar_one_or_none()
            if doc is None:
                raise ToolExecutionError(
                    "NOT_FOUND",
                    f"Document {params.document_id} not found in active workspace.",
                )
            return [
                {
                    "document_id": str(doc.id),
                    "filename": doc.filename,
                    "mime_type": doc.mime_type,
                    "file_size_bytes": doc.file_size_bytes,
                    "status": doc.status,
                    "visibility": doc.visibility,
                    "chunk_count": doc.chunk_count,
                }
            ]

        if params.query_name == "list_session_citations":
            cit_stmt = (
                select(SourceCitation)
                .join(ResearchSession, ResearchSession.id == SourceCitation.session_id)
                .where(
                    SourceCitation.session_id == self._context.session_id,
                    ResearchSession.workspace_id == ws_id,
                )
                .order_by(SourceCitation.citation_code.asc())
                .limit(params.limit)
            )
            cits = list((await db.execute(cit_stmt)).scalars().all())
            return [
                {
                    "citation_code": c.citation_code,
                    "source_type": c.source_type,
                    "title": c.title,
                    "external_url": c.external_url,
                    "document_id": str(c.document_id) if c.document_id else None,
                    "knowledge_id": str(c.knowledge_id) if c.knowledge_id else None,
                    "excerpt": c.excerpt,
                }
                for c in cits
            ]

        if params.query_name == "get_research_request_summary":
            req_stmt = (
                select(ResearchRequest, ResearchSession)
                .join(ResearchSession, ResearchSession.request_id == ResearchRequest.id)
                .where(
                    ResearchSession.id == self._context.session_id,
                    ResearchRequest.workspace_id == ws_id,
                )
            )
            pair = (await db.execute(req_stmt)).first()
            if pair is None:
                return []
            req, sess = pair
            return [
                {
                    "request_id": str(req.id),
                    "session_id": str(sess.id),
                    "title": req.title,
                    "execution_mode": req.execution_mode,
                    "research_depth": req.research_depth,
                    "session_status": sess.status,
                    "attempt_number": sess.attempt_number,
                }
            ]

        # list_prior_workspace_reports
        rep_stmt = (
            select(ResearchReport)
            .where(ResearchReport.workspace_id == ws_id)
            .order_by(ResearchReport.created_at.desc())
            .limit(params.limit)
        )
        reports = list((await db.execute(rep_stmt)).scalars().all())
        return [
            {
                "report_id": str(r.id),
                "session_id": str(r.session_id),
                "report_version": r.report_version,
                "title": r.title,
                "approval_status": r.approval_status,
            }
            for r in reports
        ]

    def _run(
        self,
        query_name: PostgresQueryName,
        document_id: str | None = None,
        limit: int = 20,
    ) -> str:
        res = _run_coro_sync(
            lambda: self.arun(query_name=query_name, document_id=document_id, limit=limit)
        )
        return res.model_dump_json()


# ---------------------------------------------------------------------------
# 2. QdrantRetrievalTool
# ---------------------------------------------------------------------------


class QdrantRetrievalInput(BaseModel):
    """Input schema for workspace-isolated Qdrant semantic search."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=1000)
    collection: Literal["document_chunks", "knowledge_entries"] = "document_chunks"
    top_k: int = Field(default=8, ge=1, le=20)
    min_score: float = Field(default=0.35, ge=0.0, le=1.0)
    document_ids: list[str] | None = None
    topic: str | None = Field(default=None, max_length=120)


class QdrantRetrievalTool(BaseTool):
    """Workspace-isolated semantic retrieval across Qdrant document_chunks and knowledge_entries."""

    name: str = "search_qdrant"
    description: str = (
        "Search tenant-isolated Qdrant vector collections ('document_chunks' or "
        "'knowledge_entries') using server-enforced workspace and ACL filters."
    )
    args_schema: type[BaseModel] = QdrantRetrievalInput

    def __init__(
        self,
        *,
        context: ToolSessionContext,
        qdrant_client: AsyncQdrantClient,
        embedder: EmbeddingProvider,
        chunks_collection: str = "document_chunks",
        knowledge_collection: str = "knowledge_entries",
        audit_sink: list[dict[str, Any]] | None = None,
    ) -> None:
        fields = type(self).model_fields
        super().__init__(name=fields["name"].default, description=fields["description"].default)
        self._context = context
        self._qdrant = qdrant_client
        self._embedder = embedder
        self._chunks_collection = chunks_collection
        self._knowledge_collection = knowledge_collection
        self._audit_sink = audit_sink

    async def arun(
        self,
        *,
        query: str,
        collection: Literal["document_chunks", "knowledge_entries"] = "document_chunks",
        top_k: int = 8,
        min_score: float = 0.35,
        document_ids: list[str] | None = None,
        topic: str | None = None,
    ) -> ToolResult:
        """Embed query and retrieve strictly workspace/ACL-filtered Qdrant hits."""
        parsed = QdrantRetrievalInput(
            query=query,
            collection=collection,
            top_k=top_k,
            min_score=min_score,
            document_ids=document_ids,
            topic=topic,
        )

        async def _op() -> ToolResult:
            vector = await self._embedder.embed_query(parsed.query)
            if parsed.collection == "knowledge_entries":
                store = KnowledgeVectorStore(
                    self._qdrant, collection_name=self._knowledge_collection
                )
                hits = await store.search(
                    workspace_id=self._context.workspace_id,
                    query_vector=vector,
                    top_k=parsed.top_k,
                    min_score=parsed.min_score,
                    topic=parsed.topic,
                )
                matches = [
                    {
                        "citation_id": f"K-{h.knowledge_id.hex[:8]}",
                        "knowledge_id": str(h.knowledge_id),
                        "topic": h.topic,
                        "claim_text": sanitize_untrusted_text(
                            h.claim_text,
                            is_html=False,
                            max_chars=2500,
                            origin=f"knowledge:{h.knowledge_id}",
                        ).text,
                        "similarity_score": h.similarity_score,
                        "composite_score": h.composite_score,
                        "source_refs": h.source_refs,
                    }
                    for h in hits
                ]
                citations = [
                    {
                        "citation_id": m["citation_id"],
                        "source_type": "knowledge",
                        "source_ref": m["knowledge_id"],
                        "title": m["topic"],
                        "excerpt": m["claim_text"],
                    }
                    for m in matches
                ]
                return ToolResult(
                    ok=True,
                    tool_name=self.name,
                    data={"collection": parsed.collection, "matches": matches},
                    untrusted_content=False,
                    citations=citations,
                )

            must_filters: list[qdrant_models.Condition] = [
                qdrant_models.FieldCondition(
                    key="workspace_id",
                    match=qdrant_models.MatchValue(value=str(self._context.workspace_id)),
                ),
                qdrant_models.FieldCondition(
                    key="is_latest",
                    match=qdrant_models.MatchValue(value=True),
                ),
                qdrant_models.Filter(
                    should=[
                        qdrant_models.FieldCondition(
                            key="visibility",
                            match=qdrant_models.MatchValue(value="workspace"),
                        ),
                        qdrant_models.FieldCondition(
                            key="owner_id",
                            match=qdrant_models.MatchValue(value=str(self._context.user_id)),
                        ),
                    ]
                ),
            ]
            allowed_doc_ids = {str(d) for d in self._context.attached_document_ids}
            requested_ids: list[str] = []
            if parsed.document_ids:
                for raw_id in parsed.document_ids:
                    try:
                        uid_str = str(uuid.UUID(raw_id))
                    except ValueError as exc:
                        raise ToolExecutionError(
                            "VALIDATION_ERROR", f"Invalid document UUID: {raw_id}"
                        ) from exc
                    if allowed_doc_ids and uid_str not in allowed_doc_ids:
                        raise ToolExecutionError(
                            "PERMISSION_DENIED",
                            f"Document {uid_str} is not attached to this session.",
                        )
                    requested_ids.append(uid_str)
            elif allowed_doc_ids:
                requested_ids = sorted(allowed_doc_ids)

            if requested_ids:
                must_filters.append(
                    qdrant_models.FieldCondition(
                        key="document_id",
                        match=qdrant_models.MatchAny(any=requested_ids),
                    )
                )

            response = await self._qdrant.query_points(
                collection_name=self._chunks_collection,
                query=vector,
                using="dense",
                query_filter=qdrant_models.Filter(must=must_filters),
                limit=parsed.top_k,
                score_threshold=parsed.min_score,
                with_payload=True,
            )

            doc_matches: list[dict[str, Any]] = []
            doc_citations: list[dict[str, Any]] = []
            for idx, pt in enumerate(response.points, start=1):
                payload = dict(pt.payload or {})
                doc_id = str(payload.get("document_id", ""))
                chunk_text = str(payload.get("text") or payload.get("chunk_text") or "")
                cleaned = sanitize_untrusted_text(
                    chunk_text,
                    is_html=False,
                    max_chars=3000,
                    origin=f"qdrant:document:{doc_id}",
                )
                cit_id = f"DOC-{idx}"
                page_no = payload.get("page_number")
                doc_matches.append(
                    {
                        "citation_id": cit_id,
                        "document_id": doc_id,
                        "filename": payload.get("filename", "document"),
                        "page_number": page_no,
                        "score": round(float(pt.score), 6),
                        "text": cleaned.text,
                    }
                )
                doc_citations.append(
                    {
                        "citation_id": cit_id,
                        "source_type": "document",
                        "source_ref": doc_id,
                        "title": str(payload.get("filename", "Uploaded Document")),
                        "excerpt": cleaned.text[:500],
                        "location": f"page {page_no}" if page_no is not None else None,
                    }
                )

            return ToolResult(
                ok=True,
                tool_name=self.name,
                data={"collection": parsed.collection, "matches": doc_matches},
                untrusted_content=True,
                citations=doc_citations,
            )

        return await execute_with_retry_and_telemetry(
            tool_name=self.name,
            transport="in_process",
            timeout_seconds=10.0,
            max_retries=2,
            args=parsed.model_dump(),
            operation=_op,
            correlation_id=self._context.correlation_id,
            workspace_id=self._context.workspace_id,
            session_id=self._context.session_id,
            agent_name=self._context.agent_name,
            audit_sink=self._audit_sink,
        )

    def _run(
        self,
        query: str,
        collection: Literal["document_chunks", "knowledge_entries"] = "document_chunks",
        top_k: int = 8,
        min_score: float = 0.35,
        document_ids: list[str] | None = None,
        topic: str | None = None,
    ) -> str:
        res = _run_coro_sync(
            lambda: self.arun(
                query=query,
                collection=collection,
                top_k=top_k,
                min_score=min_score,
                document_ids=document_ids,
                topic=topic,
            )
        )
        return res.model_dump_json()


# ---------------------------------------------------------------------------
# 3. DocumentIngestionTool
# ---------------------------------------------------------------------------


class DocumentIngestionInput(BaseModel):
    """Input schema for persisting an uploaded artifact and enqueueing ingestion."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    mime_type: str | None = None
    content_text: str | None = Field(default=None, max_length=200_000)
    content_base64: str | None = None
    visibility: Literal["workspace", "private"] = "workspace"


class DocumentIngestionTool(BaseTool):
    """Validates document MIME/magic bytes, deduplicates SHA-256, stores file, and enqueues."""

    name: str = "ingest_document"
    description: str = (
        "Validate, persist, deduplicate, and enqueue an uploaded document "
        "(PDF, TXT, MD, DOCX) for RAG indexing."
    )
    args_schema: type[BaseModel] = DocumentIngestionInput

    def __init__(
        self,
        *,
        context: ToolSessionContext,
        session_factory: SessionFactory,
        settings: Settings,
        redis_coordinator: RedisCoordinator | None = None,
        audit_sink: list[dict[str, Any]] | None = None,
    ) -> None:
        fields = type(self).model_fields
        super().__init__(name=fields["name"].default, description=fields["description"].default)
        self._context = context
        self._session_factory = session_factory
        self._storage_root = Path(settings.local_storage_dir).resolve()
        self._redis = redis_coordinator
        self._audit_sink = audit_sink

    async def arun(
        self,
        *,
        filename: str,
        mime_type: str | None = None,
        content_text: str | None = None,
        content_base64: str | None = None,
        visibility: Literal["workspace", "private"] = "workspace",
    ) -> ToolResult:
        """Store validated document metadata + bytes and push onto Redis ingestion queue."""
        parsed = DocumentIngestionInput(
            filename=filename,
            mime_type=mime_type,
            content_text=content_text,
            content_base64=content_base64,
            visibility=visibility,
        )

        async def _op() -> ToolResult:
            import hashlib

            clean_name = _SAFE_FILENAME_RE.sub("_", Path(parsed.filename).name).strip("._")
            if not clean_name:
                clean_name = "document.txt"

            resolved_mime = parsed.mime_type or _detect_mime_from_extension(clean_name)
            if resolved_mime not in _ALLOWED_UPLOAD_MIMES:
                raise ToolExecutionError(
                    "VALIDATION_ERROR",
                    f"Unsupported MIME type '{resolved_mime}'. Allowed: PDF, TXT, MD, DOCX.",
                )

            if parsed.content_base64 is not None:
                try:
                    raw_bytes = base64.b64decode(parsed.content_base64, validate=True)
                except Exception as exc:
                    raise ToolExecutionError(
                        "VALIDATION_ERROR", f"Invalid base64 payload: {exc}"
                    ) from exc
            elif parsed.content_text is not None:
                raw_bytes = parsed.content_text.encode("utf-8")
            else:
                raise ToolExecutionError(
                    "VALIDATION_ERROR",
                    "Provide either content_text or content_base64.",
                )

            if not raw_bytes or len(raw_bytes) > _MAX_UPLOAD_BYTES:
                raise ToolExecutionError(
                    "VALIDATION_ERROR",
                    f"File size must be between 1 byte and {_MAX_UPLOAD_BYTES} bytes.",
                )

            _validate_file_magic(raw_bytes, resolved_mime)
            sha256_hex = hashlib.sha256(raw_bytes).hexdigest()

            async with self._session_factory() as db:
                existing_stmt = select(Document).where(
                    Document.workspace_id == self._context.workspace_id,
                    Document.sha256_hash == sha256_hex,
                    Document.deleted_at.is_(None),
                )
                existing = (await db.execute(existing_stmt)).scalar_one_or_none()
                if existing is not None:
                    return ToolResult(
                        ok=True,
                        tool_name=self.name,
                        data={
                            "document_id": str(existing.id),
                            "deduplicated": True,
                            "status": existing.status,
                            "sha256_hash": sha256_hex,
                            "storage_key": existing.storage_key,
                        },
                    )

                doc_id = uuid.uuid4()
                ws_dir = (self._storage_root / str(self._context.workspace_id)).resolve()
                if not ws_dir.is_relative_to(self._storage_root):
                    raise ToolExecutionError("PERMISSION_DENIED", "Invalid workspace storage path.")
                ws_dir.mkdir(parents=True, exist_ok=True)
                storage_rel = f"{self._context.workspace_id}/{doc_id}_{clean_name}"
                dest = (self._storage_root / storage_rel).resolve()
                if not dest.is_relative_to(ws_dir):
                    raise ToolExecutionError("PERMISSION_DENIED", "Path traversal blocked.")
                dest.write_bytes(raw_bytes)

                doc = Document(
                    id=doc_id,
                    workspace_id=self._context.workspace_id,
                    uploaded_by=self._context.user_id,
                    visibility=parsed.visibility,
                    filename=clean_name,
                    mime_type=resolved_mime,
                    sha256_hash=sha256_hex,
                    storage_key=storage_rel,
                    file_size_bytes=len(raw_bytes),
                    status="uploaded",
                    chunk_count=0,
                )
                db.add(doc)
                await db.commit()

            enqueued = False
            if self._redis is not None:
                await self._redis.enqueue_job(
                    INGESTION_QUEUE,
                    {
                        "document_id": str(doc_id),
                        "workspace_id": str(self._context.workspace_id),
                        "storage_key": storage_rel,
                    },
                )
                enqueued = True

            return ToolResult(
                ok=True,
                tool_name=self.name,
                data={
                    "document_id": str(doc_id),
                    "deduplicated": False,
                    "status": "uploaded",
                    "enqueued": enqueued,
                    "sha256_hash": sha256_hex,
                    "storage_key": storage_rel,
                    "file_size_bytes": len(raw_bytes),
                },
            )

        return await execute_with_retry_and_telemetry(
            tool_name=self.name,
            transport="in_process",
            timeout_seconds=30.0,
            max_retries=0,
            args={
                "filename": parsed.filename,
                "mime_type": parsed.mime_type,
                "visibility": parsed.visibility,
            },
            operation=_op,
            correlation_id=self._context.correlation_id,
            workspace_id=self._context.workspace_id,
            session_id=self._context.session_id,
            agent_name=self._context.agent_name,
            audit_sink=self._audit_sink,
        )

    def _run(
        self,
        filename: str,
        mime_type: str | None = None,
        content_text: str | None = None,
        content_base64: str | None = None,
        visibility: Literal["workspace", "private"] = "workspace",
    ) -> str:
        res = _run_coro_sync(
            lambda: self.arun(
                filename=filename,
                mime_type=mime_type,
                content_text=content_text,
                content_base64=content_base64,
                visibility=visibility,
            )
        )
        return res.model_dump_json()


# ---------------------------------------------------------------------------
# 4. CitationVerificationTool
# ---------------------------------------------------------------------------


class CitationVerificationInput(BaseModel):
    """Input schema for checking cited evidence IDs against persisted session sources."""

    model_config = ConfigDict(extra="forbid")

    claim_text: str = Field(min_length=3, max_length=2000)
    cited_ids: list[str] = Field(min_length=1, max_length=20)


class CitationVerificationTool(BaseTool):
    """Verifies cited IDs resolve to real session citations and checks grounding overlap."""

    name: str = "verify_session_citations"
    description: str = (
        "Check whether cited IDs exist in session citations/evidence and evaluate lexical "
        "grounding overlap against source excerpts."
    )
    args_schema: type[BaseModel] = CitationVerificationInput

    def __init__(
        self,
        *,
        context: ToolSessionContext,
        session_factory: SessionFactory | None = None,
        in_memory_evidence: Sequence[EvidenceItem] = (),
        audit_sink: list[dict[str, Any]] | None = None,
    ) -> None:
        fields = type(self).model_fields
        super().__init__(name=fields["name"].default, description=fields["description"].default)
        self._context = context
        self._session_factory = session_factory
        self._in_memory_evidence = {item.citation_id: item for item in in_memory_evidence}
        self._audit_sink = audit_sink

    async def arun(self, *, claim_text: str, cited_ids: list[str]) -> ToolResult:
        """Verify cited IDs resolve in DB or session evidence and compute overlap."""
        parsed = CitationVerificationInput(claim_text=claim_text, cited_ids=cited_ids)

        async def _op() -> ToolResult:
            known_excerpts: dict[str, dict[str, str]] = {
                cid: {"title": item.title, "excerpt": item.excerpt, "source_ref": item.source_ref}
                for cid, item in self._in_memory_evidence.items()
            }

            if self._session_factory is not None:
                async with self._session_factory() as db:
                    rows = await QualityRepository(db).list_session_citations(
                        self._context.session_id
                    )
                for row in rows:
                    known_excerpts[row.citation_code] = {
                        "title": row.title,
                        "excerpt": row.excerpt,
                        "source_ref": row.external_url
                        or str(row.document_id or row.knowledge_id or ""),
                    }

            missing_ids = [cid for cid in parsed.cited_ids if cid not in known_excerpts]
            resolved_sources = [
                {"citation_id": cid, **known_excerpts[cid]}
                for cid in parsed.cited_ids
                if cid in known_excerpts
            ]

            claim_terms = _tokenize_grounding_terms(parsed.claim_text)
            excerpt_terms: set[str] = set()
            for src in resolved_sources:
                excerpt_terms |= _tokenize_grounding_terms(src["excerpt"])
                excerpt_terms |= _tokenize_grounding_terms(src["title"])

            matched_terms = sorted(claim_terms & excerpt_terms)
            overlap_ratio = (
                round(len(matched_terms) / max(len(claim_terms), 1), 3) if claim_terms else 0.0
            )

            if missing_ids:
                verdict = "unverified"
            elif overlap_ratio >= 0.25:
                verdict = "verified"
            else:
                verdict = "partially_supported"

            return ToolResult(
                ok=True,
                tool_name=self.name,
                data={
                    "verdict": verdict,
                    "missing_ids": missing_ids,
                    "resolved_ids": [src["citation_id"] for src in resolved_sources],
                    "overlap_ratio": overlap_ratio,
                    "matched_terms": matched_terms,
                },
                citations=resolved_sources,
            )

        return await execute_with_retry_and_telemetry(
            tool_name=self.name,
            transport="in_process",
            timeout_seconds=8.0,
            max_retries=1,
            args=parsed.model_dump(),
            operation=_op,
            correlation_id=self._context.correlation_id,
            workspace_id=self._context.workspace_id,
            session_id=self._context.session_id,
            agent_name=self._context.agent_name,
            audit_sink=self._audit_sink,
        )

    def _run(self, claim_text: str, cited_ids: list[str]) -> str:
        res = _run_coro_sync(lambda: self.arun(claim_text=claim_text, cited_ids=cited_ids))
        return res.model_dump_json()


# ---------------------------------------------------------------------------
# 5. ReportGenerationTool
# ---------------------------------------------------------------------------


class ReportGenerationInput(BaseModel):
    """Input schema for deterministic citation-validated report rendering."""

    model_config = ConfigDict(extra="forbid")

    report: StructuredResearchReport
    output_format: Literal["markdown", "html", "json"] = "markdown"
    persist_version: bool = True


def _render_report_markdown(report: StructuredResearchReport) -> str:
    lines: list[str] = [
        f"# {report.title}",
        "",
        "## Executive Summary",
        report.executive_summary.strip(),
        "",
        "## Methodology",
        report.methodology.strip(),
        "",
    ]
    for sec in report.sections:
        lines.append(f"## {sec.title}")
        lines.append(sec.markdown_body.strip())
        if sec.citation_ids:
            refs = ", ".join(f"[{cid}]" for cid in sec.citation_ids)
            lines.append(f"\n_Sources: {refs}_")
        lines.append("")

    if report.limitations:
        lines.append("## Limitations")
        lines.extend(f"- {lim}" for lim in report.limitations)
        lines.append("")

    if report.citations:
        lines.append("## References")
        for item in report.citations:
            loc = f" ({item.location})" if item.location else ""
            lines.append(f"- **[{item.citation_id}]** {item.title}{loc} — `{item.source_ref}`")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def _render_report_html(report: StructuredResearchReport) -> str:
    sections_html: list[str] = []
    for sec in report.sections:
        sec_title = escape(sec.title, quote=True)
        sec_body = escape(sec.markdown_body, quote=True).replace("\n", "<br/>")
        sections_html.append(f"<section><h2>{sec_title}</h2><p>{sec_body}</p></section>")

    lim_html = "".join(f"<li>{escape(lim, quote=True)}</li>" for lim in report.limitations)
    cit_html = "".join(
        (
            f"<li><strong>[{escape(item.citation_id, quote=True)}]</strong> "
            f"{escape(item.title, quote=True)} — "
            f"<code>{escape(item.source_ref, quote=True)}</code></li>"
        )
        for item in report.citations
    )
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{escape(report.title, quote=True)}</title></head><body>"
        f"<h1>{escape(report.title, quote=True)}</h1>"
        "<section><h2>Executive Summary</h2>"
        f"<p>{escape(report.executive_summary, quote=True)}</p></section>"
        f"<section><h2>Methodology</h2><p>{escape(report.methodology, quote=True)}</p></section>"
        f"{''.join(sections_html)}"
        f"<section><h2>Limitations</h2><ul>{lim_html}</ul></section>"
        f"<section><h2>References</h2><ul>{cit_html}</ul></section>"
        "</body></html>"
    )


class ReportGenerationTool(BaseTool):
    """Validates citation integrity and deterministically renders/persists structured reports."""

    name: str = "generate_structured_report"
    description: str = (
        "Validate all inline citation markers in a StructuredResearchReport, render "
        "Markdown/escaped-HTML/JSON, and optionally persist a new report version."
    )
    args_schema: type[BaseModel] = ReportGenerationInput

    def __init__(
        self,
        *,
        context: ToolSessionContext,
        session_factory: SessionFactory | None = None,
        audit_sink: list[dict[str, Any]] | None = None,
    ) -> None:
        fields = type(self).model_fields
        super().__init__(name=fields["name"].default, description=fields["description"].default)
        self._context = context
        self._session_factory = session_factory
        self._audit_sink = audit_sink

    async def arun(
        self,
        *,
        report: StructuredResearchReport,
        output_format: Literal["markdown", "html", "json"] = "markdown",
        persist_version: bool = True,
    ) -> ToolResult:
        """Render validated report artifact and persist version if requested."""
        parsed = ReportGenerationInput(
            report=report,
            output_format=output_format,
            persist_version=persist_version,
        )

        async def _op() -> ToolResult:
            known_ids = {item.citation_id for item in parsed.report.citations}
            referenced_ids: set[str] = set(
                _CITATION_BRACKET_RE.findall(parsed.report.executive_summary)
            )
            referenced_ids.update(_CITATION_BRACKET_RE.findall(parsed.report.methodology))
            for sec in parsed.report.sections:
                referenced_ids.update(_CITATION_BRACKET_RE.findall(sec.markdown_body))
                referenced_ids.update(sec.citation_ids)

            dangling = sorted(referenced_ids - known_ids)
            if dangling:
                raise ToolExecutionError(
                    "VALIDATION_ERROR",
                    f"Dangling citation references detected: {dangling}",
                )

            markdown_content = _render_report_markdown(parsed.report)
            if parsed.output_format == "markdown":
                rendered = markdown_content
            elif parsed.output_format == "html":
                rendered = _render_report_html(parsed.report)
            else:
                rendered = json.dumps(parsed.report.model_dump(mode="json"), indent=2)

            report_id: str | None = None
            report_version: int | None = None
            if parsed.persist_version and self._session_factory is not None:
                async with self._session_factory() as db:
                    row = await QualityRepository(db).create_report_version(
                        session_id=self._context.session_id,
                        workspace_id=self._context.workspace_id,
                        title=parsed.report.title,
                        executive_summary=parsed.report.executive_summary,
                        structured_payload=parsed.report.model_dump(mode="json"),
                        markdown_content=markdown_content,
                    )
                    await db.commit()
                    report_id = str(row.id)
                    report_version = row.report_version

            return ToolResult(
                ok=True,
                tool_name=self.name,
                data={
                    "output_format": parsed.output_format,
                    "content": rendered,
                    "report_id": report_id,
                    "report_version": report_version,
                    "citation_count": len(parsed.report.citations),
                    "generated_at_epoch": int(time.time()),
                },
                citations=[item.model_dump(mode="json") for item in parsed.report.citations],
            )

        return await execute_with_retry_and_telemetry(
            tool_name=self.name,
            transport="in_process",
            timeout_seconds=20.0,
            max_retries=0,
            args={"title": parsed.report.title, "output_format": parsed.output_format},
            operation=_op,
            correlation_id=self._context.correlation_id,
            workspace_id=self._context.workspace_id,
            session_id=self._context.session_id,
            agent_name=self._context.agent_name,
            audit_sink=self._audit_sink,
        )

    def _run(
        self,
        report: dict[str, Any] | StructuredResearchReport,
        output_format: Literal["markdown", "html", "json"] = "markdown",
        persist_version: bool = True,
    ) -> str:
        model = (
            report
            if isinstance(report, StructuredResearchReport)
            else StructuredResearchReport.model_validate(report)
        )
        res = _run_coro_sync(
            lambda: self.arun(
                report=model,
                output_format=output_format,
                persist_version=persist_version,
            )
        )
        return res.model_dump_json()


__all__ = [
    "CitationVerificationInput",
    "CitationVerificationTool",
    "DocumentIngestionInput",
    "DocumentIngestionTool",
    "PostgresQueryInput",
    "PostgresQueryName",
    "PostgresReadOnlyQueryTool",
    "QdrantRetrievalInput",
    "QdrantRetrievalTool",
    "ReportGenerationInput",
    "ReportGenerationTool",
]
