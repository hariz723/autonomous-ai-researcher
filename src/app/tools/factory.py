"""Factory wiring Layer 05 in-process CrewAI tools and MCP servers into AgentToolset."""

import json
import uuid
from collections.abc import Sequence

from qdrant_client import AsyncQdrantClient
from sqlalchemy import select

from app.cache.coordination import RedisCoordinator
from app.core.config import Settings, get_settings
from app.db.models.document import Document
from app.mcp_servers.documents_server import (
    DocumentReaderService,
    mint_document_access_token,
)
from app.mcp_servers.external_server import ExternalResearchService
from app.mcp_servers.sandbox_server import execute_python_in_sandbox
from app.orchestration.schemas import EvidenceItem
from app.orchestration.tool_interfaces import AgentToolset, ResearchToolCallbacks
from app.services.knowledge_service import EmbeddingProvider
from app.tools.contracts import ToolErrorInfo, ToolResult, ToolSessionContext
from app.tools.in_process import (
    CitationVerificationTool,
    DocumentIngestionTool,
    PostgresReadOnlyQueryTool,
    QdrantRetrievalTool,
    ReportGenerationTool,
    SessionFactory,
    _run_coro_sync,
)


def build_layer05_callbacks(
    *,
    context: ToolSessionContext,
    settings: Settings | None = None,
    session_factory: SessionFactory | None = None,
    qdrant_client: AsyncQdrantClient | None = None,
    embedder: EmbeddingProvider | None = None,
    external_service: ExternalResearchService | None = None,
    in_memory_evidence: Sequence[EvidenceItem] = (),
) -> ResearchToolCallbacks:
    """Create wired ResearchToolCallbacks backed by Layer 05 safe tools and MCP services."""
    resolved = settings or get_settings()
    ext = external_service or ExternalResearchService(resolved)
    doc_reader = DocumentReaderService(resolved)

    pg_tool = (
        PostgresReadOnlyQueryTool(context=context, session_factory=session_factory)
        if session_factory is not None
        else None
    )
    qdrant_tool = (
        QdrantRetrievalTool(
            context=context,
            qdrant_client=qdrant_client,
            embedder=embedder,
            chunks_collection=resolved.qdrant_chunks_collection,
            knowledge_collection=resolved.qdrant_knowledge_collection,
            settings=resolved,
            session_factory=session_factory,
        )
        if qdrant_client is not None and embedder is not None
        else None
    )
    citation_tool = CitationVerificationTool(
        context=context,
        session_factory=session_factory,
        in_memory_evidence=in_memory_evidence,
    )

    def _search_web(query: str, limit: int) -> str:
        return _run_coro_sync(
            lambda: ext.web_search(query=query, max_results=limit, provider="auto")
        ).model_dump_json()

    def _fetch_url(url: str) -> str:
        return _run_coro_sync(lambda: ext.extract_url_content(url=url)).model_dump_json()

    def _search_rag(query: str, limit: int) -> str:
        if qdrant_tool is None:
            return json.dumps({"ok": False, "notice": "Qdrant client or embedder not configured."})
        return qdrant_tool._run(query=query, collection="document_chunks", top_k=limit)

    def _search_knowledge(query: str, limit: int) -> str:
        if qdrant_tool is None:
            return json.dumps({"ok": False, "notice": "Qdrant client or embedder not configured."})
        return qdrant_tool._run(query=query, collection="knowledge_entries", top_k=limit)

    def _read_manifest(_: str) -> str:
        if pg_tool is None:
            return json.dumps({"ok": False, "notice": "Database session factory not configured."})
        return pg_tool._run(query_name="list_attached_documents")

    def _read_pages(document_id: str, start_page: int, end_page: int) -> str:
        if session_factory is None:
            return json.dumps({"ok": False, "notice": "Database session factory not configured."})

        async def _authorized_read() -> ToolResult:
            try:
                doc_uuid = uuid.UUID(document_id)
            except ValueError:
                return ToolResult(
                    ok=False,
                    tool_name="read_pdf_content",
                    error=ToolErrorInfo(code="VALIDATION_ERROR", message="Invalid document_id."),
                )
            async with session_factory() as db:
                row = (
                    await db.execute(
                        select(Document).where(
                            Document.id == doc_uuid,
                            Document.workspace_id == context.workspace_id,
                            Document.deleted_at.is_(None),
                        )
                    )
                ).scalar_one_or_none()
            if row is None:
                return ToolResult(
                    ok=False,
                    tool_name="read_pdf_content",
                    error=ToolErrorInfo(
                        code="PERMISSION_DENIED",
                        message="Document not found in active workspace.",
                    ),
                )
            token = mint_document_access_token(
                document_id=row.id,
                workspace_id=context.workspace_id,
                storage_key=row.storage_key,
                secret=resolved.mcp_doc_token_secret.get_secret_value(),
            )
            return await doc_reader.read_pdf_content(
                document_id=str(row.id),
                start_page=start_page,
                end_page=end_page,
                access_token=token,
            )

        return _run_coro_sync(_authorized_read).model_dump_json()

    def _verify_claim(claim_text: str, cited_ids: list[str]) -> str:
        return citation_tool._run(claim_text=claim_text, cited_ids=cited_ids)

    def _run_analysis(code: str) -> str:
        return _run_coro_sync(
            lambda: execute_python_in_sandbox(
                code,
                timeout_seconds=resolved.python_sandbox_timeout_seconds,
                memory_mb=resolved.python_sandbox_memory_mb,
            )
        ).model_dump_json()

    return ResearchToolCallbacks(
        search_web=_search_web,
        fetch_url=_fetch_url,
        search_rag=_search_rag,
        search_long_term_knowledge=_search_knowledge,
        read_document_manifest=_read_manifest,
        read_document_pages=_read_pages,
        verify_claim=_verify_claim,
        run_data_analysis=_run_analysis,
    )


def build_layer05_in_process_tools(
    *,
    context: ToolSessionContext,
    settings: Settings | None = None,
    session_factory: SessionFactory,
    qdrant_client: AsyncQdrantClient,
    embedder: EmbeddingProvider,
    redis_coordinator: RedisCoordinator | None = None,
) -> dict[str, object]:
    """Instantiate the 5 first-class Layer 05 server-bound CrewAI BaseTool instances."""
    resolved = settings or get_settings()
    return {
        "postgres_query": PostgresReadOnlyQueryTool(
            context=context,
            session_factory=session_factory,
        ),
        "qdrant_retrieval": QdrantRetrievalTool(
            context=context,
            qdrant_client=qdrant_client,
            embedder=embedder,
            chunks_collection=resolved.qdrant_chunks_collection,
            knowledge_collection=resolved.qdrant_knowledge_collection,
            settings=resolved,
            session_factory=session_factory,
        ),
        "document_ingestion": DocumentIngestionTool(
            context=context,
            session_factory=session_factory,
            settings=resolved,
            redis_coordinator=redis_coordinator,
        ),
        "citation_verification": CitationVerificationTool(
            context=context,
            session_factory=session_factory,
        ),
        "report_generation": ReportGenerationTool(
            context=context,
            session_factory=session_factory,
        ),
    }


def build_layer05_agent_toolset(
    *,
    context: ToolSessionContext,
    settings: Settings | None = None,
    session_factory: SessionFactory | None = None,
    qdrant_client: AsyncQdrantClient | None = None,
    embedder: EmbeddingProvider | None = None,
    external_service: ExternalResearchService | None = None,
    in_memory_evidence: Sequence[EvidenceItem] = (),
) -> AgentToolset:
    """Build an AgentToolset wired with Layer 05 security-hardened tool callbacks."""
    callbacks = build_layer05_callbacks(
        context=context,
        settings=settings,
        session_factory=session_factory,
        qdrant_client=qdrant_client,
        embedder=embedder,
        external_service=external_service,
        in_memory_evidence=in_memory_evidence,
    )
    return AgentToolset(callbacks=callbacks)
