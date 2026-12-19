"""Deterministic text cleaning, normalization, and PDF artifact suppression."""

import re
import unicodedata
from collections import Counter

from app.rag.extractors import ExtractedBlock, ExtractedDocument

# Null bytes, C0 controls (except \n and \t), zero-width chars, and bidi overrides
_STRIP_CHARS_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
_DEHYPHENATE_RE = re.compile(r"([A-Za-z]{2,})-\s*\n([a-z]{2,})")
_PAGE_NUMBER_LINE_RE = re.compile(
    r"^(?:page\s+\d+(?:\s*(?:of|/)\s*\d+)?|\d+\s*(?:/\s*\d+)?)$",
    re.IGNORECASE,
)


def clean_text(raw_text: str, *, dehyphenate: bool = True) -> str:
    """Apply Unicode NFC normalization, control/bidi stripping, and de-hyphenation."""
    normalized = unicodedata.normalize("NFC", raw_text)
    stripped = _STRIP_CHARS_RE.sub("", normalized)
    stripped = stripped.replace("\r\n", "\n").replace("\r", "\n")
    if dehyphenate:
        stripped = _DEHYPHENATE_RE.sub(r"\1\2", stripped)

    cleaned_lines: list[str] = []
    for line in stripped.splitlines():
        # Preserve leading indentation for markdown lists/code while collapsing inner multi-spaces
        leading_len = len(line) - len(line.lstrip(" \t"))
        leading = line[:leading_len].replace("\t", "  ")
        body = re.sub(r"[ \t]+", " ", line[leading_len:]).rstrip()
        cleaned_lines.append(f"{leading}{body}" if body else "")

    joined = "\n".join(cleaned_lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return joined.strip()


def _detect_repeated_headers_footers(blocks: list[ExtractedBlock]) -> set[str]:
    """Identify identical header/footer lines appearing on >60% of PDF pages."""
    page_edges: dict[int, tuple[str | None, str | None]] = {}
    for blk in blocks:
        if blk.page_number is None or blk.is_table:
            continue
        lines = [ln.strip() for ln in blk.text.splitlines() if ln.strip()]
        if not lines:
            continue
        first_line = lines[0]
        last_line = lines[-1] if len(lines) > 1 else None
        prev_first, prev_last = page_edges.get(blk.page_number, (None, None))
        page_edges[blk.page_number] = (
            prev_first or first_line,
            last_line or prev_last,
        )

    total_pages = len(page_edges)
    if total_pages < 3:
        return set()

    edge_counts: Counter[str] = Counter()
    for first_edge, last_edge in page_edges.values():
        seen_on_page: set[str] = set()
        for candidate in (first_edge, last_edge):
            if candidate and len(candidate) <= 120:
                seen_on_page.add(candidate)
        for item in seen_on_page:
            edge_counts[item] += 1

    threshold = total_pages * 0.6
    repeated = {line for line, count in edge_counts.items() if count > threshold}
    return repeated


def clean_extracted_document(extracted: ExtractedDocument) -> ExtractedDocument:
    """Clean every extracted block and suppress repeated PDF headers/footers."""
    is_pdf = extracted.mime_type == "application/pdf"
    repeated_edges = _detect_repeated_headers_footers(extracted.blocks) if is_pdf else set()

    cleaned_blocks: list[ExtractedBlock] = []
    for blk in extracted.blocks:
        text = clean_text(blk.text, dehyphenate=is_pdf and not blk.is_table)
        if not text:
            continue

        if is_pdf and not blk.is_table:
            lines = text.splitlines()
            if lines and (
                lines[0].strip() in repeated_edges
                or _PAGE_NUMBER_LINE_RE.match(lines[0].strip())
            ):
                lines = lines[1:]
            if lines and (
                lines[-1].strip() in repeated_edges
                or _PAGE_NUMBER_LINE_RE.match(lines[-1].strip())
            ):
                lines = lines[:-1]
            text = "\n".join(lines).strip()
            if not text:
                continue

        cleaned_blocks.append(
            ExtractedBlock(
                text=text,
                page_number=blk.page_number,
                section_heading=clean_text(blk.section_heading, dehyphenate=False)
                if blk.section_heading
                else None,
                is_table=blk.is_table,
            )
        )

    printable = sum(
        1 for blk in cleaned_blocks for ch in blk.text if not ch.isspace() and ch.isprintable()
    )
    return ExtractedDocument(
        blocks=cleaned_blocks,
        page_count=extracted.page_count,
        printable_chars=printable,
        source_title=extracted.source_title,
        mime_type=extracted.mime_type,
        metadata=extracted.metadata,
    )
