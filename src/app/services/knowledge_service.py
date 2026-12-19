"""Governance service synchronizing verified long-term knowledge across PostgreSQL & Qdrant."""

import asyncio
import uuid
from dataclasses import dataclass
from typing import Protocol

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import ConflictError, DependencyUnavailableError, NotFoundError
from app.db.models.quality import KnowledgeEntry
from app.db.repositories.knowledge_repo import KnowledgeRepository
from app.db.repositories.research_repo import ResearchRepository
from app.memory.qdrant_collections import KnowledgeHit, KnowledgeVectorStore
from app.orchestration.schemas import CandidateKnowledgeClaim


class EmbeddingProvider(Protocol):
    """Protocol for generating dense embeddings compatible with Qdrant collections."""

    model_name: str
    dimensions: int

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


class OllamaEmbeddingClient:
    """Batched embedding client calling Ollama /api/embed with retries & dim verification."""

    def __init__(
        self,
        settings: Settings,
        *,
        batch_size: int | None = None,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        self._base_url = settings.ollama_base_url.rstrip("/")
        self.model_name = settings.ollama_embedding_model
        self.dimensions = settings.ollama_embedding_dim
        self._batch_size = batch_size if batch_size is not None else settings.embed_batch_size
        self._timeout = timeout_seconds
        self._max_retries = max_retries

    async def _post_embed_batch(
        self, client: httpx.AsyncClient, batch: list[str]
    ) -> list[list[float]]:
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                resp = await client.post(
                    f"{self._base_url}/api/embed",
                    json={"model": self.model_name, "input": batch},
                )
                resp.raise_for_status()
                data = resp.json()
                raw_vectors: list[list[float]] = data["embeddings"]
                if len(raw_vectors) != len(batch):
                    raise DependencyUnavailableError(
                        "Ollama embedding response count mismatch."
                    )
                for vec in raw_vectors:
                    if len(vec) != self.dimensions:
                        raise DependencyUnavailableError(
                            f"Embedding dim mismatch: expected {self.dimensions}, got {len(vec)}."
                        )
                return raw_vectors
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                last_exc = exc
                if attempt < self._max_retries:
                    await asyncio.sleep(0.5 * (2**attempt))
                    continue
                raise DependencyUnavailableError(
                    f"Ollama embedding request failed: {exc}"
                ) from exc
        raise DependencyUnavailableError(f"Ollama embedding request failed: {last_exc}")

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            for idx in range(0, len(texts), self._batch_size):
                batch = texts[idx : idx + self._batch_size]
                batch_vectors = await self._post_embed_batch(client, batch)
                vectors.extend(batch_vectors)
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        result = await self.embed_documents([text])
        return result[0]

    async def verify_dimensions(self) -> int:
        """Probe Ollama /api/embed and confirm vector length matches configured dimensions."""
        probe = await self.embed_query("dimension check")
        return len(probe)


@dataclass(frozen=True)
class KnowledgeCommitResult:
    """Summary of committed knowledge entries."""

    committed_count: int
    entry_ids: list[uuid.UUID]


class KnowledgeService:
    """Enforces QA/HITL-only knowledge commits and PostgreSQL/Qdrant synchronization."""

    def __init__(
        self,
        *,
        db_session: AsyncSession,
        vector_store: KnowledgeVectorStore,
        embedder: EmbeddingProvider,
    ) -> None:
        self._db = db_session
        self._repo = KnowledgeRepository(db_session)
        self._research_repo = ResearchRepository(db_session)
        self._vectors = vector_store
        self._embedder = embedder

    async def commit_verified_claims(
        self,
        *,
        workspace_id: uuid.UUID,
        session_id: uuid.UUID,
        claims: list[CandidateKnowledgeClaim],
    ) -> KnowledgeCommitResult:
        """Persist approved claims to PostgreSQL and Qdrant knowledge_entries."""
        session_row = await self._research_repo.get_session(session_id, workspace_id=workspace_id)
        if session_row is None:
            raise NotFoundError("Research session not found in workspace.")
        if session_row.status not in ("finalizing", "completed"):
            raise ConflictError(
                "Long-term knowledge can only be committed for approved/finalizing sessions."
            )
        if not claims:
            return KnowledgeCommitResult(committed_count=0, entry_ids=[])

        vectors = await self._embedder.embed_documents([c.claim_text for c in claims])
        committed_ids: list[uuid.UUID] = []

        for claim, vector in zip(claims, vectors, strict=True):
            point_id = uuid.uuid4()
            entry = await self._repo.create_entry(
                workspace_id=workspace_id,
                source_session_id=session_id,
                topic=claim.topic,
                claim_text=claim.claim_text,
                confidence_score=claim.confidence,
                qdrant_point_id=point_id,
                provenance_json={
                    "citation_ids": claim.supporting_citation_ids,
                    "session_id": str(session_id),
                },
            )
            await self._vectors.upsert_entry(
                knowledge_id=entry.id,
                point_id=point_id,
                workspace_id=workspace_id,
                dense_vector=vector,
                topic=claim.topic,
                claim_text=claim.claim_text,
                confidence_score=claim.confidence,
                status="active",
                source_session_id=session_id,
                source_refs=claim.supporting_citation_ids,
                verified_at=entry.verified_at,
            )
            committed_ids.append(entry.id)

        return KnowledgeCommitResult(committed_count=len(committed_ids), entry_ids=committed_ids)

    async def search_verified_knowledge(
        self,
        *,
        workspace_id: uuid.UUID,
        query: str,
        top_k: int = 8,
        min_score: float = 0.35,
        topic: str | None = None,
    ) -> list[KnowledgeHit]:
        query_vec = await self._embedder.embed_query(query)
        return await self._vectors.search(
            workspace_id=workspace_id,
            query_vector=query_vec,
            top_k=top_k,
            min_score=min_score,
            topic=topic,
        )

    async def update_knowledge_entry(
        self,
        *,
        workspace_id: uuid.UUID,
        knowledge_id: uuid.UUID,
        claim_text: str | None = None,
        topic: str | None = None,
        status: str | None = None,
    ) -> KnowledgeEntry:
        entry = await self._repo.get_entry(knowledge_id, workspace_id=workspace_id)
        if entry is None:
            raise NotFoundError("Knowledge entry not found.")

        updated = await self._repo.update_entry(
            entry,
            claim_text=claim_text,
            topic=topic,
            status=status,
        )
        if claim_text is not None:
            new_vec = await self._embedder.embed_query(updated.claim_text)
            await self._vectors.upsert_entry(
                knowledge_id=updated.id,
                point_id=updated.qdrant_point_id,
                workspace_id=workspace_id,
                dense_vector=new_vec,
                topic=updated.topic,
                claim_text=updated.claim_text,
                confidence_score=float(updated.confidence_score),
                status=updated.status,
                source_session_id=updated.source_session_id,
                verified_at=updated.verified_at,
            )
        else:
            await self._vectors.update_metadata(
                point_id=updated.qdrant_point_id,
                workspace_id=workspace_id,
                topic=topic,
                status=status,
            )
        return updated

    async def delete_knowledge_entry(
        self,
        *,
        workspace_id: uuid.UUID,
        knowledge_id: uuid.UUID,
    ) -> None:
        deleted = await self._repo.soft_delete_entry(knowledge_id, workspace_id=workspace_id)
        if deleted is None:
            raise NotFoundError("Knowledge entry not found.")
        await self._vectors.delete_point(
            point_id=deleted.qdrant_point_id,
            workspace_id=workspace_id,
        )
