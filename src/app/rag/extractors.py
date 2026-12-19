"""Format-specific document text and structure extractors (PDF, MD, TXT, DOCX)."""

from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

import pymupdf
from charset_normalizer import from_bytes
from docx import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

MIN_EXTRACTABLE_PRINTABLE_CHARS = 30


class ExtractionError(Exception):
    """Raised when a document cannot be parsed or fails extraction guardrails."""


@dataclass(frozen=True)
class ExtractedBlock:
    """Structured text or table block extracted from a document."""

    text: str
    page_number: int | None = None
    section_heading: str | None = None
    is_table: bool = False


@dataclass(frozen=True)
class ExtractedDocument:
    """Full extraction output before cleaning and chunking."""

    blocks: list[ExtractedBlock]
    page_count: int
    printable_chars: int
    source_title: str
    mime_type: str
    metadata: dict[str, Any] = field(default_factory=dict)


def _decode_text_bytes(raw_bytes: bytes) -> str:
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        match = from_bytes(raw_bytes).best()
        if match is not None:
            return str(match)
        return raw_bytes.decode("utf-8", errors="replace")


def _count_printable_chars(blocks: list[ExtractedBlock]) -> int:
    return sum(
        1
        for blk in blocks
        for ch in blk.text
        if not ch.isspace() and ch.isprintable()
    )


def _rows_to_markdown_table(rows: list[list[str]]) -> str:
    cleaned_rows = [
        [cell.replace("\n", " ").replace("|", "\\|").strip() for cell in row]
        for row in rows
        if any(cell.strip() for cell in row)
    ]
    if not cleaned_rows:
        return ""
    col_count = max(len(r) for r in cleaned_rows)
    padded = [r + [""] * (col_count - len(r)) for r in cleaned_rows]
    header = "| " + " | ".join(padded[0]) + " |"
    separator = "| " + " | ".join("---" for _ in range(col_count)) + " |"
    body = ["| " + " | ".join(row) + " |" for row in padded[1:]]
    return "\n".join([header, separator, *body])


def _extract_pdf(
    raw_bytes: bytes,
    *,
    filename: str,
    max_pages: int,
) -> ExtractedDocument:
    blocks: list[ExtractedBlock] = []
    try:
        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")  # type: ignore[no-untyped-call]
    except Exception as exc:
        raise ExtractionError(f"Failed to parse PDF '{filename}': {exc}") from exc

    with doc:
        page_count = len(doc)
        if page_count > max_pages:
            raise ExtractionError(
                f"PDF page count ({page_count}) exceeds MAX_INGEST_PAGES ({max_pages})."
            )

        toc = doc.get_toc(simple=True) or []
        page_headings: dict[int, str] = {}
        heading_stack: list[tuple[int, str]] = []
        for level, title, page_no in toc:
            clean_title = str(title).strip()
            if not clean_title:
                continue
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((int(level), clean_title))
            breadcrumb = " > ".join(item[1] for item in heading_stack)
            page_headings.setdefault(int(page_no), breadcrumb)

        active_heading: str | None = None
        for idx in range(page_count):
            page_no = idx + 1
            if page_no in page_headings:
                active_heading = page_headings[page_no]
            page = doc[idx]
            text = str(page.get_text("text", sort=True) or "").strip()  # type: ignore[no-untyped-call]

            table_markdowns: list[str] = []
            try:
                finder = page.find_tables()  # type: ignore[no-untyped-call]
                for tbl in getattr(finder, "tables", []):
                    extracted_rows = tbl.extract()
                    if extracted_rows:
                        md_tbl = _rows_to_markdown_table(
                            [[str(c or "") for c in row] for row in extracted_rows]
                        )
                        if md_tbl:
                            table_markdowns.append(md_tbl)
            except Exception:
                table_markdowns = []

            if text:
                blocks.append(
                    ExtractedBlock(
                        text=text,
                        page_number=page_no,
                        section_heading=active_heading,
                        is_table=False,
                    )
                )
            for md_tbl in table_markdowns:
                blocks.append(
                    ExtractedBlock(
                        text=md_tbl,
                        page_number=page_no,
                        section_heading=active_heading,
                        is_table=True,
                    )
                )

    printable = _count_printable_chars(blocks)
    if printable < MIN_EXTRACTABLE_PRINTABLE_CHARS:
        raise ExtractionError("No extractable text found; OCR is not enabled in v1")

    return ExtractedDocument(
        blocks=blocks,
        page_count=page_count,
        printable_chars=printable,
        source_title=filename,
        mime_type="application/pdf",
        metadata={"extractor": "pymupdf"},
    )


def _extract_markdown(raw_bytes: bytes, *, filename: str) -> ExtractedDocument:
    decoded = _decode_text_bytes(raw_bytes)
    blocks: list[ExtractedBlock] = []
    heading_stack: list[tuple[int, str]] = []
    current_lines: list[str] = []

    def _flush() -> None:
        text = "\n".join(current_lines).strip()
        if text:
            breadcrumb = " > ".join(h[1] for h in heading_stack) if heading_stack else None
            blocks.append(
                ExtractedBlock(
                    text=text,
                    page_number=None,
                    section_heading=breadcrumb,
                    is_table=False,
                )
            )
        current_lines.clear()

    for line in decoded.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#"):
            hashes = len(stripped) - len(stripped.lstrip("#"))
            if 1 <= hashes <= 6 and (len(stripped) == hashes or stripped[hashes] == " "):
                _flush()
                heading_title = stripped[hashes:].strip()
                while heading_stack and heading_stack[-1][0] >= hashes:
                    heading_stack.pop()
                if heading_title:
                    heading_stack.append((hashes, heading_title))
                current_lines.append(line)
                continue
        current_lines.append(line)
    _flush()

    printable = _count_printable_chars(blocks)
    if printable < MIN_EXTRACTABLE_PRINTABLE_CHARS:
        raise ExtractionError("No extractable text found; OCR is not enabled in v1")

    return ExtractedDocument(
        blocks=blocks,
        page_count=1,
        printable_chars=printable,
        source_title=filename,
        mime_type="text/markdown",
        metadata={"extractor": "markdown"},
    )


def _extract_plain_text(raw_bytes: bytes, *, filename: str) -> ExtractedDocument:
    decoded = _decode_text_bytes(raw_bytes).strip()
    blocks = (
        [ExtractedBlock(text=decoded, page_number=None, section_heading=None, is_table=False)]
        if decoded
        else []
    )
    printable = _count_printable_chars(blocks)
    if printable < MIN_EXTRACTABLE_PRINTABLE_CHARS:
        raise ExtractionError("No extractable text found; OCR is not enabled in v1")

    return ExtractedDocument(
        blocks=blocks,
        page_count=1,
        printable_chars=printable,
        source_title=filename,
        mime_type="text/plain",
        metadata={"extractor": "plain_text"},
    )


def _extract_docx(raw_bytes: bytes, *, filename: str) -> ExtractedDocument:
    try:
        doc = DocxDocument(BytesIO(raw_bytes))
    except Exception as exc:
        raise ExtractionError(f"Failed to parse DOCX '{filename}': {exc}") from exc

    blocks: list[ExtractedBlock] = []
    heading_stack: list[tuple[int, str]] = []
    paragraph_buf: list[str] = []

    def _current_breadcrumb() -> str | None:
        return " > ".join(h[1] for h in heading_stack) if heading_stack else None

    def _flush_paragraphs() -> None:
        if paragraph_buf:
            text = "\n\n".join(paragraph_buf).strip()
            if text:
                blocks.append(
                    ExtractedBlock(
                        text=text,
                        page_number=None,
                        section_heading=_current_breadcrumb(),
                        is_table=False,
                    )
                )
            paragraph_buf.clear()

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name if para.style is not None else "") or ""
            if style_name.startswith("Heading"):
                _flush_paragraphs()
                try:
                    level = int(style_name.replace("Heading", "").strip().split()[0])
                except ValueError:
                    level = 1
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, text))
                paragraph_buf.append(f"{'#' * min(max(level, 1), 6)} {text}")
            else:
                paragraph_buf.append(text)
        elif isinstance(child, CT_Tbl):
            _flush_paragraphs()
            table = Table(child, doc)
            rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
            md_table = _rows_to_markdown_table(rows)
            if md_table:
                blocks.append(
                    ExtractedBlock(
                        text=md_table,
                        page_number=None,
                        section_heading=_current_breadcrumb(),
                        is_table=True,
                    )
                )

    _flush_paragraphs()
    printable = _count_printable_chars(blocks)
    if printable < MIN_EXTRACTABLE_PRINTABLE_CHARS:
        raise ExtractionError("No extractable text found; OCR is not enabled in v1")

    return ExtractedDocument(
        blocks=blocks,
        page_count=1,
        printable_chars=printable,
        source_title=filename,
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        metadata={"extractor": "python-docx"},
    )


def extract_document(
    raw_bytes: bytes,
    *,
    mime_type: str,
    filename: str,
    max_pages: int = 1000,
) -> ExtractedDocument:
    """Extract normalized structured text blocks for PDF, MD, TXT, or DOCX."""
    if mime_type == "application/pdf":
        return _extract_pdf(raw_bytes, filename=filename, max_pages=max_pages)
    if mime_type == "text/markdown":
        return _extract_markdown(raw_bytes, filename=filename)
    if mime_type == "text/plain":
        return _extract_plain_text(raw_bytes, filename=filename)
    if mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        return _extract_docx(raw_bytes, filename=filename)
    raise ExtractionError(f"Unsupported MIME type for extraction: '{mime_type}'.")
