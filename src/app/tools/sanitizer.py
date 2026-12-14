"""HTML/text sanitization and untrusted-source delimiter fencing for prompt-injection defense."""

import re
import unicodedata
from dataclasses import dataclass
from html import escape

import structlog
from bs4 import BeautifulSoup, Comment

logger = structlog.get_logger(__name__)

_HIDDEN_STYLE_RE = re.compile(
    r"(display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px|pt|em|rem)?)",
    re.IGNORECASE,
)
_ZERO_WIDTH_AND_BIDI_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff\x00-\x08\x0b\x0c\x0e-\x1f]"
)
_INJECTION_SIGNALS = (
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(?:your\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(?:in\s+)?developer\s+mode", re.IGNORECASE),
    re.compile(r"reveal\s+(?:your\s+)?(?:api[_\s]?key|secret|system\s+prompt)", re.IGNORECASE),
)


@dataclass(frozen=True)
class SanitizedContent:
    """Cleaned text plus extracted title and prompt-injection warning telemetry."""

    text: str
    title: str | None
    truncated: bool
    injection_signals_detected: list[str]


def sanitize_untrusted_text(
    raw_content: str,
    *,
    is_html: bool = False,
    max_chars: int = 15000,
    origin: str = "",
) -> SanitizedContent:
    """Strip active HTML/scripts/hidden nodes/bidi control chars and cap text length."""
    extracted_title: str | None = None
    working = raw_content

    if is_html:
        soup = BeautifulSoup(raw_content, "lxml")
        if soup.title and soup.title.string:
            extracted_title = soup.title.string.strip() or None

        for tag in soup(["script", "style", "noscript", "iframe", "svg", "object", "embed"]):
            tag.decompose()
        for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
            comment.extract()
        for el in soup.find_all(style=_HIDDEN_STYLE_RE):
            el.decompose()
        for hidden_el in soup.find_all(hidden=True):
            hidden_el.decompose()

        main_node = soup.find("article") or soup.find("main") or soup.body or soup
        working = main_node.get_text(separator="\n")

    normalized = unicodedata.normalize("NFC", working)
    cleaned = _ZERO_WIDTH_AND_BIDI_RE.sub("", normalized)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in cleaned.splitlines()]
    collapsed = "\n".join(line for line in lines if line)

    detected = [pat.pattern for pat in _INJECTION_SIGNALS if pat.search(collapsed)]
    if detected:
        logger.warning(
            "prompt_injection_pattern_detected",
            origin=origin,
            pattern_count=len(detected),
        )

    truncated = False
    if len(collapsed) > max_chars:
        collapsed = collapsed[:max_chars]
        truncated = True

    return SanitizedContent(
        text=collapsed,
        title=extracted_title,
        truncated=truncated,
        injection_signals_detected=detected,
    )


def wrap_untrusted_source(
    text: str,
    *,
    citation_id: str,
    origin: str,
) -> str:
    """Fence untrusted external/document data inside XML provenance boundaries."""
    safe_id = escape(citation_id, quote=True)
    safe_origin = escape(origin, quote=True)
    escaped_body = text.replace("</untrusted_source>", "&lt;/untrusted_source&gt;")
    return (
        f'<untrusted_source citation_id="{safe_id}" origin="{safe_origin}">\n'
        f"{escaped_body}\n"
        "</untrusted_source>"
    )
