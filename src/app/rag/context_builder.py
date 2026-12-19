"""RAG context assembly: dedup, neighbor expansion, token budget, fencing, and citations."""

import uuid
from dataclasses import dataclass
from html import escape
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.quality_repo import QualityRepository
from app.memory.qdrant_collections import DocumentChunkHit, DocumentChunkVectorStore
from app.rag.chunker import estimate_tokens
from app.rag.reranker import RankedChunk
from app.tools.sanitizer import sanitize_untrusted_text


@dataclass(frozen=True)
class FencedChunkContext:
    """Single deduplicated, fenced, citation-registered chunk in RAG output."""

    citation_id: str
    document_id: str
    version_number: int
    source_title: str
    page_number: int | None
    section_heading: str | None
    chunk_index: int
    score: float
    text: str
    fenced_xml: str
    injection_signals_detected: list[str]


@dataclass(frozen=True)
class BuiltRAGContext:
    """Packed context bundle ready for LLM/agent consumption and citation persistence."""

    chunks: list[FencedChunkContext]
    formatted_context: str
    citations: list[dict[str, Any]]
    total_tokens: int
    dropped_duplicates: int


class RAGContextBuilder:
    """Deduplicates hits, expands adjacent context windows, packs token budget, and fences XML."""

    def __init__(
        self,
        *,
        chunk_store: DocumentChunkVectorStore | None = None,
        expand_neighbors: bool = True,
        max_context_tokens: int = 4000,
    ) -> None:
        self._chunk_store = chunk_store
        self._expand_neighbors = expand_neighbors
        self._max_context_tokens = max_context_tokens

    @staticmethod
    def _wrap_rag_source(
        text: str,
        *,
        citation_id: str,
        title: str,
        page_number: int | None,
        section_heading: str | None,
        score: float,
    ) -> str:
        attrs = [
            f'citation_id="{escape(citation_id, quote=True)}"',
            f'title="{escape(title, quote=True)}"',
        ]
        if page_number is not None:
            attrs.append(f'page="{page_number}"')
        if section_heading:
            attrs.append(f'section="{escape(section_heading, quote=True)}"')
        attrs.append(f'score="{score:.2f}"')
        safe_body = escape(text, quote=False)
        return f"<untrusted_source {' '.join(attrs)}>\n{safe_body}\n</untrusted_source>"

    async def build(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        ranked_hits: list[RankedChunk],
        session_id: uuid.UUID | None = None,
        db_session: AsyncSession | None = None,
        citation_prefix: str = "C",
    ) -> BuiltRAGContext:
        """Assemble deduplicated, neighbor-expanded, fenced RAG context and register citations."""
        deduped: list[RankedChunk] = []
        seen_hashes: set[str] = set()
        dropped_duplicates = 0

        for item in ranked_hits:
            chash = item.hit.content_hash or f"{item.hit.document_id}:{item.hit.chunk_index}"
            if chash in seen_hashes:
                dropped_duplicates += 1
                continue
            seen_hashes.add(chash)
            deduped.append(item)

        # Fetch +-1 neighbor chunks for top 3 hits when enabled
        neighbors: dict[tuple[str, int], DocumentChunkHit] = {}
        if self._expand_neighbors and self._chunk_store is not None and deduped:
            pairs: list[tuple[str, int]] = []
            for item in deduped[:3]:
                doc_id = item.hit.document_id
                c_idx = item.hit.chunk_index
                if c_idx > 0:
                    pairs.append((doc_id, c_idx - 1))
                pairs.append((doc_id, c_idx + 1))
            if pairs:
                neighbors = await self._chunk_store.fetch_neighbors(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    doc_chunk_pairs=pairs,
                )

        selected_chunks: list[FencedChunkContext] = []
        citations_out: list[dict[str, Any]] = []
        citation_records: list[dict[str, Any]] = []
        tokens_used = 0
        counter = 0

        for item in deduped:
            hit = item.hit
            parts: list[str] = []
            prev_neighbor = neighbors.get((hit.document_id, hit.chunk_index - 1))
            if prev_neighbor is not None and prev_neighbor.content_hash not in seen_hashes:
                parts.append(prev_neighbor.text)
            parts.append(hit.text)
            next_neighbor = neighbors.get((hit.document_id, hit.chunk_index + 1))
            if next_neighbor is not None and next_neighbor.content_hash not in seen_hashes:
                parts.append(next_neighbor.text)

            combined_raw = "\n\n".join(p for p in parts if p).strip()
            sanitized = sanitize_untrusted_text(
                combined_raw,
                is_html=False,
                max_chars=6000,
                origin=f"qdrant:document:{hit.document_id}:chunk:{hit.chunk_index}",
            )
            if not sanitized.text:
                continue

            # If neighbor expansion overflows token budget, fall back to core hit text
            chunk_tokens = estimate_tokens(sanitized.text)
            if tokens_used + chunk_tokens > self._max_context_tokens and len(parts) > 1:
                sanitized = sanitize_untrusted_text(
                    hit.text,
                    is_html=False,
                    max_chars=4000,
                    origin=f"qdrant:document:{hit.document_id}:chunk:{hit.chunk_index}",
                )
                chunk_tokens = estimate_tokens(sanitized.text)

            if selected_chunks and (tokens_used + chunk_tokens) > self._max_context_tokens:
                break

            counter += 1
            citation_id = f"{citation_prefix}-{counter:03d}"
            fenced = self._wrap_rag_source(
                sanitized.text,
                citation_id=citation_id,
                title=hit.source_title,
                page_number=hit.page_number,
                section_heading=hit.section_heading,
                score=item.rerank_score,
            )
            tokens_used += chunk_tokens

            selected_chunks.append(
                FencedChunkContext(
                    citation_id=citation_id,
                    document_id=hit.document_id,
                    version_number=hit.version_number,
                    source_title=hit.source_title,
                    page_number=hit.page_number,
                    section_heading=hit.section_heading,
                    chunk_index=hit.chunk_index,
                    score=item.rerank_score,
                    text=sanitized.text,
                    fenced_xml=fenced,
                    injection_signals_detected=sanitized.injection_signals_detected,
                )
            )
            loc_parts = []
            if hit.page_number is not None:
                loc_parts.append(f"page {hit.page_number}")
            if hit.section_heading:
                loc_parts.append(hit.section_heading)
            location_str = " | ".join(loc_parts) if loc_parts else None

            citations_out.append(
                {
                    "citation_id": citation_id,
                    "source_type": "document",
                    "source_ref": hit.document_id,
                    "title": hit.source_title,
                    "excerpt": sanitized.text[:500],
                    "location": location_str,
                    "version_number": hit.version_number,
                    "page_number": hit.page_number,
                    "section_heading": hit.section_heading,
                }
            )
            try:
                doc_uuid: uuid.UUID | None = uuid.UUID(hit.document_id)
            except ValueError:
                doc_uuid = None
            citation_records.append(
                {
                    "citation_code": citation_id,
                    "source_type": "document",
                    "document_id": doc_uuid,
                    "title": hit.source_title[:500],
                    "excerpt": sanitized.text[:1500],
                    "location_meta": {
                        "version_number": hit.version_number,
                        "page_number": hit.page_number,
                        "section_heading": hit.section_heading,
                        "chunk_index": hit.chunk_index,
                    },
                }
            )

        if session_id is not None and db_session is not None and citation_records:
            await QualityRepository(db_session).add_citations(
                session_id=session_id,
                citations=citation_records,
            )

        formatted = "\n\n".join(c.fenced_xml for c in selected_chunks)
        return BuiltRAGContext(
            chunks=selected_chunks,
            formatted_context=formatted,
            citations=citations_out,
            total_tokens=tokens_used,
            dropped_duplicates=dropped_duplicates,
        )
