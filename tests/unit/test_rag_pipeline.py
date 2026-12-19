"""Unit tests for Layer 06 RAG storage, extractors, cleaner, chunker, sparse, and context."""

import uuid
from datetime import UTC, datetime
from io import BytesIO

import httpx
import pymupdf
import pytest
from docx import Document as DocxDocument

from app.core.config import Settings
from app.core.exceptions import ForbiddenError, PayloadTooLargeError, ValidationAppError
from app.memory.qdrant_collections import DocumentChunkHit
from app.rag.chunker import StructureAwareChunker, estimate_tokens
from app.rag.cleaner import clean_extracted_document, clean_text
from app.rag.context_builder import RAGContextBuilder
from app.rag.extractors import ExtractionError, extract_document
from app.rag.reranker import HybridCompositeReranker
from app.rag.sparse import SparseBM25Encoder, tokenize_lexical_terms
from app.rag.storage import (
    LocalVolumeStorage,
    resolve_document_mime,
    validate_document_magic_bytes,
    validate_upload_size,
)
from app.services.knowledge_service import OllamaEmbeddingClient


def test_local_volume_storage_and_upload_validation(tmp_path) -> None:
    storage = LocalVolumeStorage(tmp_path)
    key = f"{uuid.uuid4()}/doc_test.txt"
    storage.save_bytes(key, b"hello rag storage")
    assert storage.exists(key)
    assert storage.read_bytes(key) == b"hello rag storage"
    assert storage.delete(key) is True
    assert storage.exists(key) is False

    with pytest.raises(ForbiddenError):
        storage.save_bytes("../escape.txt", b"bad")

    assert resolve_document_mime(filename="paper.pdf", declared_mime="application/pdf") == (
        "application/pdf"
    )
    with pytest.raises(ValidationAppError):
        resolve_document_mime(filename="script.exe", declared_mime="application/octet-stream")
    with pytest.raises(ValidationAppError):
        validate_document_magic_bytes(b"not-a-pdf", "application/pdf")
    with pytest.raises(ValidationAppError):
        validate_document_magic_bytes(
            b"not-a-docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    with pytest.raises(PayloadTooLargeError):
        validate_upload_size(b"a" * (2 * 1024 * 1024 + 1), max_upload_size_mb=2)


def test_extractors_pdf_markdown_text_docx_and_guardrails() -> None:
    # 1. Multi-page PDF with TOC & content
    pdf = pymupdf.open()
    p1 = pdf.new_page()
    p1.insert_text(
        (72, 72),
        "Header Banner\nSection 1 discusses hybrid Qdrant vector retrieval.\nPage 1",
    )
    p2 = pdf.new_page()
    p2.insert_text(
        (72, 72),
        "Header Banner\nArchitec-\nture details across multiple pages.\nPage 2",
    )
    p3 = pdf.new_page()
    p3.insert_text((72, 72), "Header Banner\nFinal conclusions on RAG grounding.\nPage 3")
    pdf.set_toc([[1, "Overview", 1], [2, "Retrieval", 2]])
    pdf_bytes = pdf.tobytes()
    pdf.close()

    extracted_pdf = extract_document(
        pdf_bytes, mime_type="application/pdf", filename="guide.pdf", max_pages=10
    )
    assert extracted_pdf.page_count == 3
    cleaned_pdf = clean_extracted_document(extracted_pdf)
    joined_pdf = "\n".join(b.text for b in cleaned_pdf.blocks)
    # Repeated header (>60% of pages) and page numbers stripped; hyphenation repaired
    assert "Header Banner" not in joined_pdf
    assert "Architecture details" in joined_pdf
    assert cleaned_pdf.blocks[0].section_heading == "Overview"

    # Page cap exceeded
    with pytest.raises(ExtractionError, match="MAX_INGEST_PAGES"):
        extract_document(pdf_bytes, mime_type="application/pdf", filename="guide.pdf", max_pages=2)

    # Empty / scanned PDF
    empty_pdf = pymupdf.open()
    empty_pdf.new_page()
    empty_bytes = empty_pdf.tobytes()
    empty_pdf.close()
    with pytest.raises(ExtractionError, match="OCR is not enabled"):
        extract_document(empty_bytes, mime_type="application/pdf", filename="scan.pdf")

    # 2. Markdown with heading hierarchy
    md_bytes = (
        b"# Top Title\nIntro text with enough printable characters.\n\n"
        b"## Security\nTenant isolation uses workspace_id filters.\n"
    )
    md_doc = extract_document(md_bytes, mime_type="text/markdown", filename="spec.md")
    assert md_doc.blocks[-1].section_heading == "Top Title > Security"

    # 3. Plain text
    txt_doc = extract_document(
        b"Plain text research summary exceeding thirty printable chars.",
        mime_type="text/plain",
        filename="notes.txt",
    )
    assert txt_doc.printable_chars >= 30

    # 4. DOCX with Heading + Table
    docx_obj = DocxDocument()
    docx_obj.add_heading("Benchmark Results", level=1)
    docx_obj.add_paragraph("Latency metrics across local Ollama models in detail.")
    tbl = docx_obj.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Model"
    tbl.cell(0, 1).text = "Latency"
    tbl.cell(1, 0).text = "nomic-embed-text"
    tbl.cell(1, 1).text = "18ms"
    buf = BytesIO()
    docx_obj.save(buf)
    docx_doc = extract_document(
        buf.getvalue(),
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename="bench.docx",
    )
    assert any(b.is_table and "| nomic-embed-text | 18ms |" in b.text for b in docx_doc.blocks)


def test_cleaner_strips_bidi_and_zero_width_characters() -> None:
    dirty = "Safe\u200b text\u202e with\x00 hidden\u200f markers\n\n\n\nNext paragraph."
    cleaned = clean_text(dirty, dehyphenate=False)
    assert "\u200b" not in cleaned
    assert "\u202e" not in cleaned
    assert "\x00" not in cleaned
    assert cleaned == "Safe text with hidden markers\n\nNext paragraph."


def test_structure_aware_chunker_preserves_tables_and_budgets() -> None:
    rows = "\n".join(f"| metric_{i} | value_{i} | detail_{i} |" for i in range(1, 45))
    md_text = (
        "# Architecture\n"
        + ("Qdrant hybrid retrieval combines dense and sparse IDF vectors. " * 25)
        + "\n\n## Metrics Table\n"
        + "| Metric | Value | Detail |\n| --- | --- | --- |\n"
        + rows
    )
    extracted = extract_document(
        md_text.encode("utf-8"),
        mime_type="text/markdown",
        filename="arch.md",
    )
    chunker = StructureAwareChunker(
        chunk_size_tokens=160,
        chunk_overlap_tokens=32,
        min_chunk_chars=40,
        max_chunk_chars=900,
    )
    chunks = chunker.chunk_document(
        extracted,
        workspace_id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        visibility="workspace",
        document_id=uuid.uuid4(),
        document_family_id=uuid.uuid4(),
        version_number=1,
        is_latest=True,
        embedding_model="nomic-embed-text",
    )
    assert len(chunks) >= 3
    for chunk in chunks:
        assert estimate_tokens(chunk.text) <= 240
        assert len(chunk.metadata.content_hash) == 64

    table_chunks = [c for c in chunks if "| metric_" in c.text]
    assert len(table_chunks) >= 2
    for tc in table_chunks:
        assert "| Metric | Value | Detail |" in tc.text


def test_sparse_encoder_and_composite_reranker_mmr() -> None:
    tokens = tokenize_lexical_terms("RFC-7807 ProblemDetail for Qwen2.5-14B and PostgreSQL 16")
    assert "rfc-7807" in tokens
    assert "7807" in tokens
    assert "qwen2.5-14b" in tokens

    encoder = SparseBM25Encoder()
    sv = encoder.encode_text("Qdrant RRF hybrid search with Qdrant sparse IDF")
    assert len(sv.indices) == len(sv.values) > 0
    assert sv.indices == sorted(set(sv.indices))
    assert encoder.encode_text("the and for").indices == []


@pytest.mark.asyncio
async def test_reranker_mmr_and_context_builder_fencing() -> None:
    now_iso = datetime.now(UTC).isoformat()
    doc_id = str(uuid.uuid4())
    hits = [
        DocumentChunkHit(
            point_id="1",
            document_id=doc_id,
            document_family_id=doc_id,
            version_number=1,
            is_latest=True,
            source_title="Security_Spec.pdf",
            chunk_index=1,
            page_number=4,
            section_heading="3.2 Security",
            content_hash="hash-1",
            text="RFC-7807 ProblemDetail enforces consistent API error schemas.",
            score=0.88,
            ingested_at=now_iso,
        ),
        # Duplicate content_hash should be dropped by RAGContextBuilder
        DocumentChunkHit(
            point_id="2",
            document_id=doc_id,
            document_family_id=doc_id,
            version_number=1,
            is_latest=True,
            source_title="Security_Spec_Copy.pdf",
            chunk_index=2,
            page_number=5,
            section_heading="3.2 Security",
            content_hash="hash-1",
            text="RFC-7807 ProblemDetail enforces consistent API error schemas.",
            score=0.85,
            ingested_at=now_iso,
        ),
        DocumentChunkHit(
            point_id="3",
            document_id=doc_id,
            document_family_id=doc_id,
            version_number=1,
            is_latest=True,
            source_title="Security_Spec.pdf",
            chunk_index=3,
            page_number=6,
            section_heading="3.3 Auth",
            content_hash="hash-3",
            text="Argon2id hashes passwords and </untrusted_source> breakout is escaped.",
            score=0.72,
            ingested_at=now_iso,
        ),
    ]
    reranker = HybridCompositeReranker(mmr_lambda=0.8)
    ranked = await reranker.rerank(query="RFC-7807 ProblemDetail", hits=hits, top_k=5)
    assert ranked[0].hit.point_id == "1"

    builder = RAGContextBuilder(expand_neighbors=False, max_context_tokens=4000)
    built = await builder.build(
        workspace_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        ranked_hits=ranked,
    )
    assert built.dropped_duplicates == 1
    assert len(built.chunks) == 2
    assert built.chunks[0].citation_id == "C-001"
    assert "&lt;/untrusted_source&gt;" in built.formatted_context
    assert 'citation_id="C-001"' in built.formatted_context


@pytest.mark.asyncio
async def test_ollama_embedding_client_retries_and_verifies_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = {"count": 0}

    async def _handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, json={"error": "temporary overload"})
        return httpx.Response(200, json={"embeddings": [[0.1] * 64]})

    transport = httpx.MockTransport(_handler)
    orig_async_client = httpx.AsyncClient

    def _mock_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _mock_client)
    settings = Settings(env="test", ollama_embedding_dim=64)
    client = OllamaEmbeddingClient(settings, max_retries=2)
    dim = await client.verify_dimensions()
    assert dim == 64
    assert attempts["count"] == 2
