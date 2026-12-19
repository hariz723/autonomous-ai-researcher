"""Online RAG retrieval service implementing hybrid search, reranking, and 5-tier fallback."""

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.memory.qdrant_collections import (
    DocumentChunkVectorStore,
    KnowledgeHit,
    KnowledgeVectorStore,
)
from app.rag.context_builder import BuiltRAGContext, RAGContextBuilder
from app.rag.reranker import HybridCompositeReranker, RankedChunk, Reranker, build_reranker
from app.rag.sparse import SparseBM25Encoder, tokenize_lexical_terms
from app.services.knowledge_service import EmbeddingProvider

RetrievalStatus = Literal[
    "ok",
    "low_confidence",
    "workspace_fallback",
    "knowledge_fallback",
    "no_relevant_evidence",
]


@dataclass(frozen=True)
class SessionRetrievalContext:
    """Immutable server-bound tenant & attachment context passed to RAGService."""

    workspace_id: uuid.UUID
    user_id: uuid.UUID
    session_id: uuid.UUID | None = None
    attached_document_ids: tuple[uuid.UUID, ...] = ()
    allow_workspace_fallback: bool = True
    allow_external_search: bool = True


@dataclass(frozen=True)
class RAGRetrievalResponse:
    """Structured output from RAGService.retrieve including fallback tier & citations."""

    status: RetrievalStatus
    fallback_tier: int
    low_confidence: bool
    context: BuiltRAGContext
    knowledge_hits: list[KnowledgeHit] = field(default_factory=list)
    escalation_hints: list[str] = field(default_factory=list)
    identified_gap: str | None = None

    def to_tool_payload(self) -> dict[str, Any]:
        """Serialize retrieval response for CrewAI tools and API diagnostics."""
        matches = [
            {
                "citation_id": c.citation_id,
                "document_id": c.document_id,
                "version_number": c.version_number,
                "filename": c.source_title,
                "page_number": c.page_number,
                "section_heading": c.section_heading,
                "chunk_index": c.chunk_index,
                "score": c.score,
                "text": c.text,
                "fenced_xml": c.fenced_xml,
            }
            for c in self.context.chunks
        ]
        knowledge_matches = [
            {
                "citation_id": f"K-{k.knowledge_id.hex[:8]}",
                "knowledge_id": str(k.knowledge_id),
                "topic": k.topic,
                "claim_text": k.claim_text,
                "composite_score": k.composite_score,
                "source_refs": k.source_refs,
            }
            for k in self.knowledge_hits
        ]
        return {
            "status": self.status,
            "fallback_tier": self.fallback_tier,
            "low_confidence": self.low_confidence,
            "total_tokens": self.context.total_tokens,
            "dropped_duplicates": self.context.dropped_duplicates,
            "matches": matches,
            "knowledge_matches": knowledge_matches,
            "formatted_context": self.context.formatted_context,
            "escalation_hints": self.escalation_hints,
            "identified_gap": self.identified_gap,
        }


class RAGService:
    """Orchestrates hybrid Qdrant retrieval, reranking, context assembly, and fallback ladder."""

    def __init__(
        self,
        *,
        settings: Settings,
        chunk_store: DocumentChunkVectorStore,
        embedder: EmbeddingProvider,
        knowledge_store: KnowledgeVectorStore | None = None,
        sparse_encoder: SparseBM25Encoder | None = None,
        reranker: Reranker | None = None,
        context_builder: RAGContextBuilder | None = None,
    ) -> None:
        self._settings = settings
        self._chunk_store = chunk_store
        self._embedder = embedder
        self._knowledge_store = knowledge_store
        self._sparse = sparse_encoder or SparseBM25Encoder()
        self._reranker = reranker or build_reranker(settings)
        self._context_builder = context_builder or RAGContextBuilder(
            chunk_store=chunk_store,
            expand_neighbors=settings.rag_expand_neighbors,
            max_context_tokens=settings.max_rag_context_tokens,
        )

    async def _search_and_rerank(
        self,
        *,
        ctx: SessionRetrievalContext,
        query: str,
        dense_vec: list[float],
        top_k: int,
        min_score: float,
        attached_document_ids: tuple[uuid.UUID, ...] | None,
        pinned_document_ids: tuple[uuid.UUID, ...] | None,
    ) -> list[RankedChunk]:
        sparse_vec = self._sparse.encode_text(query)
        raw_hits = await self._chunk_store.hybrid_search(
            workspace_id=ctx.workspace_id,
            user_id=ctx.user_id,
            dense_query=dense_vec,
            sparse_query=sparse_vec,
            limit=30,
            min_score=None if sparse_vec.indices else min_score,
            only_latest=True,
            attached_document_ids=attached_document_ids,
            pinned_document_ids=pinned_document_ids,
        )
        ranked = await self._reranker.rerank(query=query, hits=raw_hits, top_k=top_k)
        return [r for r in ranked if r.rerank_score >= min_score]

    async def retrieve(
        self,
        *,
        ctx: SessionRetrievalContext,
        query: str,
        top_k: int = 8,
        min_score: float | None = None,
        pinned_document_ids: tuple[uuid.UUID, ...] | None = None,
        db_session: AsyncSession | None = None,
    ) -> RAGRetrievalResponse:
        """Execute hybrid retrieval with automatic 5-tier fallback ladder (Layer 06 Section 11)."""
        primary_threshold = min_score if min_score is not None else self._settings.rag_min_score
        relaxed_threshold = min(self._settings.rag_fallback_min_score, primary_threshold)
        dense_vec = await self._embedder.embed_query(query)

        attached_scope: tuple[uuid.UUID, ...] | None = (
            ctx.attached_document_ids if ctx.attached_document_ids else None
        )

        # Tier 0: Primary Hybrid RRF + Rerank
        ranked = await self._search_and_rerank(
            ctx=ctx,
            query=query,
            dense_vec=dense_vec,
            top_k=top_k,
            min_score=primary_threshold,
            attached_document_ids=attached_scope,
            pinned_document_ids=pinned_document_ids,
        )
        if ranked:
            built = await self._context_builder.build(
                workspace_id=ctx.workspace_id,
                user_id=ctx.user_id,
                ranked_hits=ranked,
                session_id=ctx.session_id,
                db_session=db_session,
            )
            return RAGRetrievalResponse(
                status="ok",
                fallback_tier=0,
                low_confidence=False,
                context=built,
            )

        # Tier 1: Query reformulation (sub-keywords) + threshold relax (0.20)
        sub_terms = tokenize_lexical_terms(query)
        reformulated_query = " ".join(sub_terms[:8]) if sub_terms else query
        relaxed_ranked = await self._search_and_rerank(
            ctx=ctx,
            query=reformulated_query,
            dense_vec=dense_vec,
            top_k=top_k,
            min_score=relaxed_threshold,
            attached_document_ids=attached_scope,
            pinned_document_ids=pinned_document_ids,
        )
        if len(relaxed_ranked) >= 2 or (relaxed_ranked and not ctx.allow_workspace_fallback):
            built = await self._context_builder.build(
                workspace_id=ctx.workspace_id,
                user_id=ctx.user_id,
                ranked_hits=relaxed_ranked,
                session_id=ctx.session_id,
                db_session=db_session,
            )
            return RAGRetrievalResponse(
                status="low_confidence",
                fallback_tier=1,
                low_confidence=True,
                context=built,
            )

        # Tier 2: Expand from attached_document_ids to all accessible workspace docs
        if attached_scope is not None and ctx.allow_workspace_fallback and not pinned_document_ids:
            ws_ranked = await self._search_and_rerank(
                ctx=ctx,
                query=query,
                dense_vec=dense_vec,
                top_k=top_k,
                min_score=relaxed_threshold,
                attached_document_ids=None,
                pinned_document_ids=None,
            )
            if ws_ranked:
                built = await self._context_builder.build(
                    workspace_id=ctx.workspace_id,
                    user_id=ctx.user_id,
                    ranked_hits=ws_ranked,
                    session_id=ctx.session_id,
                    db_session=db_session,
                )
                return RAGRetrievalResponse(
                    status="workspace_fallback",
                    fallback_tier=2,
                    low_confidence=True,
                    context=built,
                )

        if relaxed_ranked:
            built = await self._context_builder.build(
                workspace_id=ctx.workspace_id,
                user_id=ctx.user_id,
                ranked_hits=relaxed_ranked,
                session_id=ctx.session_id,
                db_session=db_session,
            )
            return RAGRetrievalResponse(
                status="low_confidence",
                fallback_tier=1,
                low_confidence=True,
                context=built,
            )

        # Tier 3: Long-Term Knowledge fallback (knowledge_entries)
        knowledge_hits: list[KnowledgeHit] = []
        if self._knowledge_store is not None:
            knowledge_hits = await self._knowledge_store.search(
                workspace_id=ctx.workspace_id,
                query_vector=dense_vec,
                top_k=min(top_k, 6),
                min_score=relaxed_threshold,
            )
        if knowledge_hits:
            empty_ctx = BuiltRAGContext(
                chunks=[],
                formatted_context="",
                citations=[
                    {
                        "citation_id": f"K-{k.knowledge_id.hex[:8]}",
                        "source_type": "knowledge",
                        "source_ref": str(k.knowledge_id),
                        "title": k.topic,
                        "excerpt": k.claim_text[:500],
                    }
                    for k in knowledge_hits
                ],
                total_tokens=0,
                dropped_duplicates=0,
            )
            return RAGRetrievalResponse(
                status="knowledge_fallback",
                fallback_tier=3,
                low_confidence=True,
                context=empty_ctx,
                knowledge_hits=knowledge_hits,
            )

        # Tier 4 & 5: Escalation hint & explicit evidence gap declaration
        hints = ["read_pdf_content"]
        if ctx.allow_external_search:
            hints.append("web_search")

        empty_ctx = BuiltRAGContext(
            chunks=[],
            formatted_context="",
            citations=[],
            total_tokens=0,
            dropped_duplicates=0,
        )
        return RAGRetrievalResponse(
            status="no_relevant_evidence",
            fallback_tier=5,
            low_confidence=True,
            context=empty_ctx,
            escalation_hints=hints,
            identified_gap=(
                f"No relevant document or knowledge evidence found for query: '{query}'."
            ),
        )


def build_default_reranker() -> HybridCompositeReranker:
    """Convenience factory for default local composite reranker."""
    return HybridCompositeReranker()
