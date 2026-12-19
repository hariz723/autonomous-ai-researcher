"""Offline RAG retrieval evaluation benchmark verifying Hit Rate@8, Recall@8, and MRR."""

import uuid

import pytest

from app.memory.qdrant_collections import DocumentChunkHit
from app.rag.chunker import StructureAwareChunker
from app.rag.cleaner import clean_extracted_document
from app.rag.extractors import extract_document
from app.rag.reranker import HybridCompositeReranker
from app.rag.sparse import SparseBM25Encoder

_GOLDEN_DOCS: dict[str, bytes] = {
    "security.md": (
        b"# Security Controls\n"
        b"All REST API error payloads conform to RFC-7807 ProblemDetail with correlation_id.\n\n"
        b"## SSRF Firewall\n"
        b"SafeHTTPClient blocks RFC1918 private subnets, loopback 127.0.0.1, "
        b"and link-local 169.254.169.254.\n"
    ),
    "orchestration.md": (
        b"# Multi-Agent Orchestration\n"
        b"AutonomousResearchFlow coordinates 11 specialized CrewAI agents across 4 crews.\n\n"
        b"## Self-Correction Budget\n"
        b"Quality Assurance enforces MAX_SELF_CORRECTION_ITERATIONS=2 "
        b"and EVAL_MIN_OVERALL_SCORE=0.80.\n"
    ),
    "storage_rag.md": (
        b"# RAG Pipeline\n"
        b"Qdrant document_chunks combines dense Ollama nomic-embed-text vectors "
        b"with sparse BM25-IDF.\n\n"
        b"## Versioning\n"
        b"Document family uploads increment version_number and flip prior "
        b"is_latest flags to false.\n"
    ),
}

_GOLDEN_QUERIES: list[tuple[str, str]] = [
    ("RFC-7807 ProblemDetail correlation_id", "security.md"),
    ("SafeHTTPClient blocks 169.254.169.254 SSRF", "security.md"),
    ("MAX_SELF_CORRECTION_ITERATIONS CrewAI agents", "orchestration.md"),
    ("nomic-embed-text sparse BM25-IDF Qdrant", "storage_rag.md"),
    ("document_family version_number is_latest", "storage_rag.md"),
]


@pytest.mark.asyncio
async def test_offline_rag_retrieval_quality_benchmark() -> None:
    ws_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    chunker = StructureAwareChunker(
        chunk_size_tokens=180,
        chunk_overlap_tokens=30,
        min_chunk_chars=30,
    )
    encoder = SparseBM25Encoder()
    reranker = HybridCompositeReranker(mmr_lambda=0.8)

    corpus_chunks: list[tuple[str, str, int, str | None, str, str]] = []
    for fname, raw in _GOLDEN_DOCS.items():
        extracted = clean_extracted_document(
            extract_document(raw, mime_type="text/markdown", filename=fname)
        )
        doc_id = uuid.uuid4()
        chunks = chunker.chunk_document(
            extracted,
            workspace_id=ws_id,
            owner_id=owner_id,
            visibility="workspace",
            document_id=doc_id,
            document_family_id=doc_id,
            version_number=1,
            is_latest=True,
            embedding_model="nomic-embed-text",
        )
        for ch in chunks:
            corpus_chunks.append(
                (
                    str(doc_id),
                    fname,
                    ch.metadata.chunk_index,
                    ch.metadata.section_heading,
                    ch.metadata.content_hash,
                    ch.text,
                )
            )

    hits_at_8 = 0
    recalls_at_8: list[float] = []
    reciprocal_ranks: list[float] = []

    for query, expected_file in _GOLDEN_QUERIES:
        q_sparse = encoder.encode_text(query)
        q_map = dict(zip(q_sparse.indices, q_sparse.values, strict=True))

        scored_hits: list[DocumentChunkHit] = []
        for doc_id, fname, c_idx, heading, chash, text in corpus_chunks:
            c_sparse = encoder.encode_text(text)
            c_map = dict(zip(c_sparse.indices, c_sparse.values, strict=True))
            dot = sum(q_map[idx] * c_map[idx] for idx in q_map.keys() & c_map.keys())
            norm_q = sum(v * v for v in q_map.values()) ** 0.5 or 1.0
            norm_c = sum(v * v for v in c_map.values()) ** 0.5 or 1.0
            cosine = dot / (norm_q * norm_c)
            scored_hits.append(
                DocumentChunkHit(
                    point_id=f"{doc_id}:{c_idx}",
                    document_id=doc_id,
                    document_family_id=doc_id,
                    version_number=1,
                    is_latest=True,
                    source_title=fname,
                    chunk_index=c_idx,
                    page_number=None,
                    section_heading=heading,
                    content_hash=chash,
                    text=text,
                    score=cosine,
                    ingested_at="2026-12-18T00:00:00+00:00",
                )
            )

        scored_hits.sort(key=lambda h: h.score, reverse=True)
        ranked = await reranker.rerank(query=query, hits=scored_hits[:30], top_k=8)
        top_files = [r.hit.source_title for r in ranked]

        if expected_file in top_files:
            hits_at_8 += 1
            rank = top_files.index(expected_file) + 1
            reciprocal_ranks.append(1.0 / rank)
            recalls_at_8.append(1.0)
        else:
            reciprocal_ranks.append(0.0)
            recalls_at_8.append(0.0)

    hit_rate = hits_at_8 / len(_GOLDEN_QUERIES)
    context_recall = sum(recalls_at_8) / len(recalls_at_8)
    mrr = sum(reciprocal_ranks) / len(reciprocal_ranks)

    assert hit_rate >= 0.90
    assert context_recall >= 0.80
    assert mrr >= 0.70
