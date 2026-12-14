"""CrewAI BaseTool protocol interfaces with injectable callbacks for Phases 3 and 4."""

import ast
import json
import operator
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from crewai.tools import BaseTool
from pydantic import BaseModel, Field


class QueryInput(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=5, ge=1, le=20)


class UrlInput(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class DocumentReadInput(BaseModel):
    document_id: str = Field(min_length=1, max_length=128)
    start_page: int = Field(default=1, ge=1, le=2000)
    end_page: int = Field(default=5, ge=1, le=2000)


class MathExpressionInput(BaseModel):
    expression: str = Field(min_length=1, max_length=300)


class EvidenceVerifyInput(BaseModel):
    claim_text: str = Field(min_length=2, max_length=2000)
    cited_ids: list[str] = Field(default_factory=list)


@dataclass
class ResearchToolCallbacks:
    """Injectable callbacks wired to live RAG (Phase 3) and MCP/Tools (Phase 4)."""

    search_web: Callable[[str, int], str] | None = None
    fetch_url: Callable[[str], str] | None = None
    search_rag: Callable[[str, int], str] | None = None
    search_long_term_knowledge: Callable[[str, int], str] | None = None
    read_document_manifest: Callable[[str], str] | None = None
    read_document_pages: Callable[[str, int, int], str] | None = None
    lookup_evidence: Callable[[str, int], str] | None = None
    verify_claim: Callable[[str, list[str]], str] | None = None
    run_data_analysis: Callable[[str], str] | None = None


class _CallbackTool(BaseTool):
    """Base helper executing an optional callback or returning a structured stub message."""

    _callback: Callable[..., str] | None = None
    _fallback_notice: str = "Tool backend not wired yet."

    def __init__(
        self,
        callback: Callable[..., str] | None = None,
        fallback_notice: str = "Tool backend not wired yet.",
    ) -> None:
        fields = type(self).model_fields
        super().__init__(
            name=fields["name"].default,
            description=fields["description"].default,
        )
        self._callback = callback
        self._fallback_notice = fallback_notice

    def _invoke(self, *args: Any) -> str:
        if self._callback is None:
            return json.dumps({"ok": False, "notice": self._fallback_notice})
        return self._callback(*args)


class WebSearchTool(_CallbackTool):
    name: str = "web_search"
    description: str = "Search public web, arXiv, and Wikipedia sources."
    args_schema: type[BaseModel] = QueryInput

    def __init__(self, callback: Callable[[str, int], str] | None = None) -> None:
        super().__init__(callback, "External web search backend pending Phase 4 wiring.")

    def _run(self, query: str, limit: int = 5) -> str:
        return self._invoke(query, limit)


class SafeWebFetchTool(_CallbackTool):
    name: str = "extract_url_content"
    description: str = "Safely extract sanitized text from an external HTTP/HTTPS URL."
    args_schema: type[BaseModel] = UrlInput

    def __init__(self, callback: Callable[[str], str] | None = None) -> None:
        super().__init__(callback, "SSRF-guarded URL extractor pending Phase 4 wiring.")

    def _run(self, url: str) -> str:
        return self._invoke(url)


class DocumentManifestTool(_CallbackTool):
    name: str = "read_document_manifest"
    description: str = "Inspect attached workspace document metadata and page counts."
    args_schema: type[BaseModel] = QueryInput

    def __init__(self, callback: Callable[[str], str] | None = None) -> None:
        super().__init__(callback, "Document manifest query pending Phase 3 wiring.")

    def _run(self, query: str, limit: int = 5) -> str:
        if self._callback is None:
            return json.dumps({"ok": False, "notice": self._fallback_notice})
        return self._callback(query)


class DocumentSectionReaderTool(_CallbackTool):
    name: str = "read_pdf_content"
    description: str = "Read bounded page ranges and sections from an attached document."
    args_schema: type[BaseModel] = DocumentReadInput

    def __init__(self, callback: Callable[[str, int, int], str] | None = None) -> None:
        super().__init__(callback, "PDF/Document reader pending Phase 3/4 wiring.")

    def _run(self, document_id: str, start_page: int = 1, end_page: int = 5) -> str:
        return self._invoke(document_id, start_page, end_page)


class DocumentRAGSearchTool(_CallbackTool):
    name: str = "search_document_rag"
    description: str = "Retrieve semantically relevant chunks from uploaded documents."
    args_schema: type[BaseModel] = QueryInput

    def __init__(self, callback: Callable[[str, int], str] | None = None) -> None:
        super().__init__(callback, "Qdrant RAG retrieval pending Phase 3 wiring.")

    def _run(self, query: str, limit: int = 5) -> str:
        return self._invoke(query, limit)


class LongTermKnowledgeSearchTool(_CallbackTool):
    name: str = "search_long_term_knowledge"
    description: str = "Search verified workspace institutional knowledge entries."
    args_schema: type[BaseModel] = QueryInput

    def __init__(self, callback: Callable[[str, int], str] | None = None) -> None:
        super().__init__(callback, "Long-term knowledge Qdrant retrieval pending Phase 3 wiring.")

    def _run(self, query: str, limit: int = 5) -> str:
        return self._invoke(query, limit)


class EvidenceLookupTool(_CallbackTool):
    name: str = "lookup_session_evidence"
    description: str = "Inspect collected session citations and evidence excerpts."
    args_schema: type[BaseModel] = QueryInput

    def __init__(self, callback: Callable[[str, int], str] | None = None) -> None:
        super().__init__(callback, "No session evidence lookup callback provided.")

    def _run(self, query: str, limit: int = 5) -> str:
        return self._invoke(query, limit)


class CitationVerificationTool(_CallbackTool):
    name: str = "verify_citations"
    description: str = "Verify whether cited IDs exist and support a factual claim."
    args_schema: type[BaseModel] = EvidenceVerifyInput

    def __init__(self, callback: Callable[[str, list[str]], str] | None = None) -> None:
        super().__init__(callback, "Citation verification service pending Phase 4 wiring.")

    def _run(self, claim_text: str, cited_ids: list[str] | None = None) -> str:
        return self._invoke(claim_text, cited_ids or [])


_SAFE_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}
_SAFE_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _eval_ast_math(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast_math(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
        return _SAFE_BIN_OPS[type(node.op)](_eval_ast_math(node.left), _eval_ast_math(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
        return _SAFE_UNARY_OPS[type(node.op)](_eval_ast_math(node.operand))
    raise ValueError("Unsupported arithmetic AST node.")


class SafeCalculatorTool(BaseTool):
    """Deterministic AST-only arithmetic calculator (never invokes eval or exec)."""

    name: str = "safe_calculator"
    description: str = "Evaluate arithmetic expressions deterministically without eval()."
    args_schema: type[BaseModel] = MathExpressionInput

    def _run(self, expression: str) -> str:
        try:
            tree = ast.parse(expression.strip(), mode="eval")
            value = _eval_ast_math(tree)
            return json.dumps({"ok": True, "expression": expression, "result": value})
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)})


@dataclass
class AgentToolset:
    """Pre-built least-privilege tool instances shared cleanly across agents."""

    callbacks: ResearchToolCallbacks = field(default_factory=ResearchToolCallbacks)

    def __post_init__(self) -> None:
        self.web_search = WebSearchTool(self.callbacks.search_web)
        self.web_fetch = SafeWebFetchTool(self.callbacks.fetch_url)
        self.doc_manifest = DocumentManifestTool(self.callbacks.read_document_manifest)
        self.doc_reader = DocumentSectionReaderTool(self.callbacks.read_document_pages)
        self.doc_rag = DocumentRAGSearchTool(self.callbacks.search_rag)
        self.knowledge_search = LongTermKnowledgeSearchTool(
            self.callbacks.search_long_term_knowledge
        )
        self.evidence_lookup = EvidenceLookupTool(self.callbacks.lookup_evidence)
        self.citation_verify = CitationVerificationTool(self.callbacks.verify_claim)
        self.calculator = SafeCalculatorTool()
