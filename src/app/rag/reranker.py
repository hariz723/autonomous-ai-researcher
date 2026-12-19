"""Pluggable RAG rerankers: HybridCompositeReranker (MMR) and optional Ollama cross-encoder."""

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import httpx

from app.core.config import Settings
from app.memory.qdrant_collections import DocumentChunkHit
from app.rag.sparse import tokenize_lexical_terms


@dataclass(frozen=True)
class RankedChunk:
    """Reranked document chunk with composite relevance score."""

    hit: DocumentChunkHit
    rerank_score: float
    lexical_overlap: float


class Reranker(Protocol):
    """Protocol for reranking top RRF retrieval candidates."""

    async def rerank(
        self,
        *,
        query: str,
        hits: list[DocumentChunkHit],
        top_k: int = 8,
    ) -> list[RankedChunk]: ...


def _jaccard_similarity(tokens_a: set[str], tokens_b: set[str]) -> float:
    if not tokens_a or not tokens_b:
        return 0.0
    union = len(tokens_a | tokens_b)
    if union == 0:
        return 0.0
    return len(tokens_a & tokens_b) / union


def _recency_boost(ingested_at_iso: str, is_latest: bool) -> float:
    base = 0.5 if is_latest else 0.0
    if not ingested_at_iso:
        return base + 0.25
    try:
        dt = datetime.fromisoformat(ingested_at_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        age_days = max(0.0, (datetime.now(UTC) - dt).total_seconds() / 86400.0)
        return base + 0.5 * math.exp(-age_days / 90.0)
    except ValueError:
        return base + 0.25


class HybridCompositeReranker:
    """Fast local reranker combining RRF score, exact term/heading overlap, recency, and MMR."""

    def __init__(self, *, mmr_lambda: float = 0.8) -> None:
        self._mmr_lambda = mmr_lambda

    async def rerank(
        self,
        *,
        query: str,
        hits: list[DocumentChunkHit],
        top_k: int = 8,
    ) -> list[RankedChunk]:
        if not hits:
            return []

        query_tokens = set(tokenize_lexical_terms(query))
        max_raw = max((h.score for h in hits), default=1.0) or 1.0

        scored: list[tuple[RankedChunk, set[str]]] = []
        for hit in hits:
            # Normalize RRF rank score cleanly while preserving strong signal when top score is low
            norm_rrf = min(1.0, hit.score / max_raw) if max_raw > 0 else 0.0
            body_tokens = set(tokenize_lexical_terms(hit.text))
            heading_tokens = set(tokenize_lexical_terms(hit.section_heading or ""))
            title_tokens = set(tokenize_lexical_terms(hit.source_title))

            if query_tokens:
                body_overlap = len(query_tokens & body_tokens) / len(query_tokens)
                heading_overlap = len(query_tokens & (heading_tokens | title_tokens)) / len(
                    query_tokens
                )
                lexical_overlap = min(1.0, (0.7 * body_overlap) + (0.3 * heading_overlap))
            else:
                lexical_overlap = 0.0

            recency = _recency_boost(hit.ingested_at, hit.is_latest)
            # Composite blends RRF retrieval signal, lexical overlap, and recency/versioning
            composite = (0.65 * norm_rrf) + (0.25 * lexical_overlap) + (0.10 * recency)
            # Penalize pure rank matches that share zero terms and low raw similarity
            if query_tokens and lexical_overlap == 0.0 and hit.score < 0.25:
                composite *= 0.45

            ranked = RankedChunk(
                hit=hit,
                rerank_score=round(min(1.0, composite), 6),
                lexical_overlap=round(lexical_overlap, 4),
            )
            scored.append((ranked, body_tokens))

        # Maximal Marginal Relevance (MMR) selection to maximize diversity across chunks
        remaining = list(scored)
        selected: list[tuple[RankedChunk, set[str]]] = []
        limit = min(top_k, len(remaining))

        while remaining and len(selected) < limit:
            best_idx = 0
            best_mmr = float("-inf")
            for idx, (cand, cand_tokens) in enumerate(remaining):
                if not selected:
                    mmr_val = cand.rerank_score
                else:
                    max_sim = max(
                        _jaccard_similarity(cand_tokens, sel_tokens)
                        for _, sel_tokens in selected
                    )
                    mmr_val = (self._mmr_lambda * cand.rerank_score) - (
                        (1.0 - self._mmr_lambda) * max_sim
                    )
                if mmr_val > best_mmr:
                    best_mmr = mmr_val
                    best_idx = idx
            selected.append(remaining.pop(best_idx))

        return [item[0] for item in selected]


class OllamaCrossEncoderReranker:
    """Optional Ollama-scored reranker falling back safely to HybridCompositeReranker."""

    def __init__(
        self,
        settings: Settings,
        *,
        fallback: HybridCompositeReranker | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._base_url = settings.ollama_base_url.rstrip("/")
        self._model = settings.ollama_fast_model
        self._fallback = fallback or HybridCompositeReranker()
        self._timeout = timeout_seconds

    async def rerank(
        self,
        *,
        query: str,
        hits: list[DocumentChunkHit],
        top_k: int = 8,
    ) -> list[RankedChunk]:
        base_ranked = await self._fallback.rerank(query=query, hits=hits, top_k=min(20, len(hits)))
        if not base_ranked:
            return []

        candidates_payload = [
            {"idx": i, "excerpt": rc.hit.text[:400]}
            for i, rc in enumerate(base_ranked)
        ]
        prompt = (
            "Score each passage from 0.0 to 1.0 for relevance to the query. "
            "Return ONLY a JSON array of floats in exact order.\n"
            f"Query: {query}\n"
            f"Passages: {json.dumps(candidates_payload)}"
        )
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/api/generate",
                    json={"model": self._model, "prompt": prompt, "stream": False},
                )
                resp.raise_for_status()
                raw_text = str(resp.json().get("response", "")).strip()
                scores = json.loads(raw_text)
                if not isinstance(scores, list) or len(scores) != len(base_ranked):
                    return base_ranked[:top_k]
                rescored = [
                    RankedChunk(
                        hit=rc.hit,
                        rerank_score=round(
                            (0.6 * max(0.0, min(1.0, float(s)))) + (0.4 * rc.rerank_score), 6
                        ),
                        lexical_overlap=rc.lexical_overlap,
                    )
                    for rc, s in zip(base_ranked, scores, strict=True)
                ]
                rescored.sort(key=lambda r: r.rerank_score, reverse=True)
                return rescored[:top_k]
        except Exception:
            return base_ranked[:top_k]


def build_reranker(settings: Settings) -> Reranker:
    """Instantiate configured Reranker implementation."""
    if settings.reranker_mode == "cross_encoder":
        return OllamaCrossEncoderReranker(settings)
    return HybridCompositeReranker()
