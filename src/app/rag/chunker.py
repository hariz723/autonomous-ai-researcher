"""Structure-aware text & Markdown-table chunker emitting typed ChunkMetadata."""

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.rag.extractors import ExtractedBlock, ExtractedDocument

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_TABLE_BLOCK_RE = re.compile(
    r"((?:^\|[^\n]+\|\s*\n)+)",
    re.MULTILINE,
)


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator aligned with embedding model context bounds."""
    if not text:
        return 0
    char_est = max(1, len(text) // 4)
    word_est = int(len(text.split()) * 1.3)
    return max(char_est, word_est)


@dataclass(frozen=True)
class ChunkMetadata:
    """Typed Qdrant payload schema for a document chunk (Layer 06 Section 5)."""

    workspace_id: str
    owner_id: str
    visibility: str
    document_id: str
    document_family_id: str
    version_number: int
    is_latest: bool
    source_title: str
    mime_type: str
    chunk_index: int
    page_number: int | None
    section_heading: str | None
    char_start: int
    char_end: int
    token_count: int
    content_hash: str
    embedding_model: str
    ingested_at: str

    def to_payload(self, chunk_text: str) -> dict[str, Any]:
        """Serialize metadata plus chunk text into a Qdrant point payload."""
        return {
            "workspace_id": self.workspace_id,
            "owner_id": self.owner_id,
            "visibility": self.visibility,
            "document_id": self.document_id,
            "document_family_id": self.document_family_id,
            "version_number": self.version_number,
            "is_latest": self.is_latest,
            "source_title": self.source_title,
            "filename": self.source_title,
            "mime_type": self.mime_type,
            "chunk_index": self.chunk_index,
            "page_number": self.page_number,
            "section_heading": self.section_heading,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "token_count": self.token_count,
            "content_hash": self.content_hash,
            "embedding_model": self.embedding_model,
            "ingested_at": self.ingested_at,
            "text": chunk_text,
        }


@dataclass(frozen=True)
class DocumentChunk:
    """Indexed document chunk containing text and full provenance metadata."""

    text: str
    metadata: ChunkMetadata


class StructureAwareChunker:
    """Recursive structure-aware chunker preserving headings, tables, and overlap."""

    def __init__(
        self,
        *,
        chunk_size_tokens: int = 512,
        chunk_overlap_tokens: int = 80,
        min_chunk_chars: int = 60,
        max_chunks_per_doc: int = 5000,
        max_chunk_chars: int = 2048,
    ) -> None:
        self._chunk_size_tokens = chunk_size_tokens
        self._chunk_overlap_tokens = min(chunk_overlap_tokens, max(0, chunk_size_tokens - 16))
        self._min_chunk_chars = min_chunk_chars
        self._max_chunks_per_doc = max_chunks_per_doc
        self._max_chunk_chars = max_chunk_chars

    def _fits_budget(self, text: str, *, max_tokens: int | None = None) -> bool:
        limit = max_tokens or self._chunk_size_tokens
        return estimate_tokens(text) <= limit and len(text) <= self._max_chunk_chars

    def _split_markdown_table(self, table_text: str) -> list[str]:
        """Keep Markdown tables intact up to 1.5x budget, or split rows repeating the header."""
        lines = [ln.rstrip() for ln in table_text.strip().splitlines() if ln.strip()]
        if not lines:
            return []
        max_table_tokens = int(self._chunk_size_tokens * 1.5)
        joined = "\n".join(lines)
        if estimate_tokens(joined) <= max_table_tokens and len(joined) <= int(
            self._max_chunk_chars * 1.5
        ):
            return [joined]

        if len(lines) >= 2 and set(lines[1].replace("|", "").replace("-", "").strip()) == set():
            header_lines = lines[:2]
            data_rows = lines[2:]
        else:
            header_lines = [lines[0]]
            data_rows = lines[1:]

        chunks: list[str] = []
        current_rows: list[str] = list(header_lines)
        for row in data_rows:
            candidate = "\n".join([*current_rows, row])
            if len(current_rows) > len(header_lines) and not self._fits_budget(candidate):
                chunks.append("\n".join(current_rows))
                current_rows = [*header_lines, row]
            else:
                current_rows.append(row)
        if len(current_rows) > len(header_lines) or not chunks:
            chunks.append("\n".join(current_rows))
        return chunks

    def _split_recursive(self, text: str) -> list[str]:
        stripped = text.strip()
        if not stripped:
            return []
        if self._fits_budget(stripped):
            return [stripped]

        for separator in ("\n## ", "\n### ", "\n\n", "\n"):
            if separator in stripped:
                parts = stripped.split(separator)
                rejoined_parts: list[str] = []
                for idx, part in enumerate(parts):
                    piece = f"{separator.lstrip()}{part}" if (
                        idx > 0 and separator.startswith("\n#")
                    ) else part
                    if piece.strip():
                        rejoined_parts.append(piece.strip())
                if len(rejoined_parts) > 1:
                    return self._pack_segments(rejoined_parts, joiner="\n\n")

        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(stripped) if s.strip()]
        if len(sentences) > 1:
            return self._pack_segments(sentences, joiner=" ")

        # Hard word/char split fallback
        words = stripped.split()
        if len(words) > 1:
            return self._pack_segments(words, joiner=" ")

        return [
            stripped[i : i + self._max_chunk_chars]
            for i in range(0, len(stripped), max(1, self._max_chunk_chars - 128))
        ]

    def _tail_overlap(self, text: str) -> str:
        if self._chunk_overlap_tokens <= 0 or not text:
            return ""
        words = text.split()
        approx_words = max(1, int(self._chunk_overlap_tokens / 1.3))
        if len(words) <= approx_words:
            return text
        return " ".join(words[-approx_words:])

    def _pack_segments(self, segments: list[str], *, joiner: str) -> list[str]:
        packed: list[str] = []
        current = ""
        for seg in segments:
            if not self._fits_budget(seg):
                if current:
                    packed.append(current)
                    current = ""
                packed.extend(self._split_recursive(seg))
                continue

            candidate = f"{current}{joiner}{seg}" if current else seg
            if self._fits_budget(candidate):
                current = candidate
            else:
                if current:
                    packed.append(current)
                overlap = self._tail_overlap(current)
                with_overlap = f"{overlap}{joiner}{seg}" if overlap else seg
                current = with_overlap if self._fits_budget(with_overlap) else seg
        if current:
            packed.append(current)
        return packed

    def _chunk_block(self, block: ExtractedBlock) -> list[tuple[str, bool]]:
        if block.is_table:
            return [(t, True) for t in self._split_markdown_table(block.text)]

        # Split out embedded Markdown tables inside prose blocks (e.g. Markdown uploads)
        segments: list[tuple[str, bool]] = []
        cursor = 0
        for match in _TABLE_BLOCK_RE.finditer(block.text):
            table_candidate = match.group(1).strip()
            if "|" in table_candidate and "\n" in table_candidate:
                prefix = block.text[cursor : match.start()].strip()
                if prefix:
                    for piece in self._split_recursive(prefix):
                        segments.append((piece, False))
                for tbl_piece in self._split_markdown_table(table_candidate):
                    segments.append((tbl_piece, True))
                cursor = match.end()
        tail = block.text[cursor:].strip()
        if tail:
            for piece in self._split_recursive(tail):
                segments.append((piece, False))
        return segments

    def chunk_document(
        self,
        document: ExtractedDocument,
        *,
        workspace_id: uuid.UUID,
        owner_id: uuid.UUID,
        visibility: str,
        document_id: uuid.UUID,
        document_family_id: uuid.UUID,
        version_number: int,
        is_latest: bool,
        embedding_model: str,
        ingested_at: datetime | None = None,
    ) -> list[DocumentChunk]:
        """Chunk a cleaned ExtractedDocument into typed DocumentChunk items."""
        ingested_iso = (ingested_at or datetime.now(UTC)).isoformat()
        raw_pieces: list[tuple[str, ExtractedBlock]] = []
        total_chars = sum(len(blk.text) for blk in document.blocks)

        for blk in document.blocks:
            for piece_text, _is_tbl in self._chunk_block(blk):
                if (
                    len(piece_text) < self._min_chunk_chars
                    and total_chars >= self._min_chunk_chars
                    and len(raw_pieces) > 0
                ):
                    continue
                heading = blk.section_heading
                final_text = piece_text
                if (
                    heading
                    and not piece_text.lstrip().startswith("#")
                    and heading.lower() not in piece_text[:120].lower()
                ):
                    prefixed = f"[{heading}]\n{piece_text}"
                    if self._fits_budget(prefixed):
                        final_text = prefixed
                raw_pieces.append((final_text, blk))
                if len(raw_pieces) >= self._max_chunks_per_doc:
                    break
            if len(raw_pieces) >= self._max_chunks_per_doc:
                break

        chunks: list[DocumentChunk] = []
        char_cursor = 0
        for idx, (chunk_text, src_blk) in enumerate(raw_pieces):
            char_start = char_cursor
            char_end = char_start + len(chunk_text)
            char_cursor = char_end + 1
            content_hash = hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()
            meta = ChunkMetadata(
                workspace_id=str(workspace_id),
                owner_id=str(owner_id),
                visibility=visibility,
                document_id=str(document_id),
                document_family_id=str(document_family_id),
                version_number=version_number,
                is_latest=is_latest,
                source_title=document.source_title,
                mime_type=document.mime_type,
                chunk_index=idx,
                page_number=src_blk.page_number,
                section_heading=src_blk.section_heading,
                char_start=char_start,
                char_end=char_end,
                token_count=estimate_tokens(chunk_text),
                content_hash=content_hash,
                embedding_model=embedding_model,
                ingested_at=ingested_iso,
            )
            chunks.append(DocumentChunk(text=chunk_text, metadata=meta))
        return chunks
