"""Qdrant collection bootstrap and workspace-isolated long-term knowledge vector store."""

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models

from app.core.exceptions import ForbiddenError, ValidationAppError


@dataclass(frozen=True)
class KnowledgeHit:
    """Ranked long-term knowledge match retrieved from Qdrant."""

    knowledge_id: uuid.UUID
    point_id: str
    topic: str
    claim_text: str
    similarity_score: float
    confidence_score: float
    composite_score: float
    source_session_id: str | None
    source_refs: list[str]
    verified_at: str


class QdrantCollectionManager:
    """Idempotently initializes document_chunks and knowledge_entries collections & indexes."""

    def __init__(
        self,
        client: AsyncQdrantClient,
        *,
        chunks_collection: str = "document_chunks",
        knowledge_collection: str = "knowledge_entries",
    ) -> None:
        self._client = client
        self._chunks_collection = chunks_collection
        self._knowledge_collection = knowledge_collection

    async def ensure_collections(self, embedding_dim: int) -> None:
        """Create dense+sparse collections and payload indexes if they do not exist."""
        await self._ensure_collection(
            name=self._chunks_collection,
            embedding_dim=embedding_dim,
            payload_indexes={
                "workspace_id": models.PayloadSchemaType.KEYWORD,
                "owner_id": models.PayloadSchemaType.KEYWORD,
                "visibility": models.PayloadSchemaType.KEYWORD,
                "document_id": models.PayloadSchemaType.KEYWORD,
                "document_family_id": models.PayloadSchemaType.KEYWORD,
                "is_latest": models.PayloadSchemaType.BOOL,
                "version_number": models.PayloadSchemaType.INTEGER,
            },
        )
        await self._ensure_collection(
            name=self._knowledge_collection,
            embedding_dim=embedding_dim,
            payload_indexes={
                "workspace_id": models.PayloadSchemaType.KEYWORD,
                "knowledge_id": models.PayloadSchemaType.KEYWORD,
                "source_session_id": models.PayloadSchemaType.KEYWORD,
                "topic": models.PayloadSchemaType.KEYWORD,
                "status": models.PayloadSchemaType.KEYWORD,
            },
        )

    async def _ensure_collection(
        self,
        *,
        name: str,
        embedding_dim: int,
        payload_indexes: dict[str, models.PayloadSchemaType],
    ) -> None:
        exists = await self._client.collection_exists(name)
        if not exists:
            await self._client.create_collection(
                collection_name=name,
                vectors_config={
                    "dense": models.VectorParams(
                        size=embedding_dim,
                        distance=models.Distance.COSINE,
                    )
                },
                sparse_vectors_config={
                    "sparse": models.SparseVectorParams(modifier=models.Modifier.IDF)
                },
                hnsw_config=models.HnswConfigDiff(m=16, ef_construct=128),
            )

        for field_name, schema in payload_indexes.items():
            await self._client.create_payload_index(
                collection_name=name,
                field_name=field_name,
                field_schema=schema,
            )


def compute_composite_knowledge_score(
    *,
    similarity: float,
    confidence: float,
    verified_at_iso: str,
    now: datetime | None = None,
) -> float:
    """Rank knowledge via 0.75 * similarity + 0.15 * confidence + 0.10 * recency_decay."""
    current = now or datetime.now(UTC)
    try:
        verified_dt = datetime.fromisoformat(verified_at_iso.replace("Z", "+00:00"))
        if verified_dt.tzinfo is None:
            verified_dt = verified_dt.replace(tzinfo=UTC)
        age_days = max(0.0, (current - verified_dt).total_seconds() / 86400.0)
    except ValueError:
        age_days = 30.0
    recency_decay = math.exp(-age_days / 90.0)
    return round((0.75 * similarity) + (0.15 * confidence) + (0.10 * recency_decay), 6)


class KnowledgeVectorStore:
    """Tenant-isolated Qdrant store for verified long-term institutional knowledge."""

    def __init__(
        self,
        client: AsyncQdrantClient,
        *,
        collection_name: str = "knowledge_entries",
    ) -> None:
        self._client = client
        self._collection = collection_name

    @staticmethod
    def _require_workspace_id(workspace_id: uuid.UUID | str | None) -> str:
        if workspace_id is None or not str(workspace_id).strip():
            raise ForbiddenError("workspace_id is mandatory for Qdrant knowledge queries.")
        try:
            return str(uuid.UUID(str(workspace_id)))
        except ValueError as exc:
            raise ValidationAppError("workspace_id must be a valid UUID.") from exc

    async def upsert_entry(
        self,
        *,
        knowledge_id: uuid.UUID,
        point_id: uuid.UUID,
        workspace_id: uuid.UUID,
        dense_vector: list[float],
        topic: str,
        claim_text: str,
        confidence_score: float,
        status: str = "active",
        source_session_id: uuid.UUID | None = None,
        source_refs: list[str] | None = None,
        verified_at: datetime | None = None,
    ) -> None:
        ws_str = self._require_workspace_id(workspace_id)
        verified_iso = (verified_at or datetime.now(UTC)).isoformat()
        payload: dict[str, Any] = {
            "workspace_id": ws_str,
            "knowledge_id": str(knowledge_id),
            "source_session_id": str(source_session_id) if source_session_id else None,
            "topic": topic,
            "status": status,
            "confidence_score": float(confidence_score),
            "claim_text": claim_text,
            "source_refs": source_refs or [],
            "verified_at": verified_iso,
        }
        await self._client.upsert(
            collection_name=self._collection,
            points=[
                models.PointStruct(
                    id=str(point_id),
                    vector={"dense": dense_vector},
                    payload=payload,
                )
            ],
        )

    async def search(
        self,
        *,
        workspace_id: uuid.UUID,
        query_vector: list[float],
        top_k: int = 8,
        min_score: float = 0.35,
        topic: str | None = None,
    ) -> list[KnowledgeHit]:
        ws_str = self._require_workspace_id(workspace_id)
        conditions: list[models.Condition] = [
            models.FieldCondition(key="workspace_id", match=models.MatchValue(value=ws_str)),
            models.FieldCondition(key="status", match=models.MatchValue(value="active")),
        ]
        if topic:
            conditions.append(
                models.FieldCondition(key="topic", match=models.MatchValue(value=topic))
            )

        response = await self._client.query_points(
            collection_name=self._collection,
            query=query_vector,
            using="dense",
            query_filter=models.Filter(must=conditions),
            limit=max(top_k * 2, top_k),
            score_threshold=min_score,
            with_payload=True,
        )

        hits: list[KnowledgeHit] = []
        for point in response.points:
            payload = point.payload or {}
            confidence = float(payload.get("confidence_score", 0.5))
            verified_at = str(payload.get("verified_at", ""))
            composite = compute_composite_knowledge_score(
                similarity=float(point.score),
                confidence=confidence,
                verified_at_iso=verified_at,
            )
            hits.append(
                KnowledgeHit(
                    knowledge_id=uuid.UUID(str(payload["knowledge_id"])),
                    point_id=str(point.id),
                    topic=str(payload.get("topic", "")),
                    claim_text=str(payload.get("claim_text", "")),
                    similarity_score=float(point.score),
                    confidence_score=confidence,
                    composite_score=composite,
                    source_session_id=(
                        str(payload["source_session_id"])
                        if payload.get("source_session_id")
                        else None
                    ),
                    source_refs=[str(x) for x in payload.get("source_refs", [])],
                    verified_at=verified_at,
                )
            )
        hits.sort(key=lambda h: h.composite_score, reverse=True)
        return hits[:top_k]

    async def update_metadata(
        self,
        *,
        point_id: uuid.UUID,
        workspace_id: uuid.UUID,
        claim_text: str | None = None,
        topic: str | None = None,
        status: str | None = None,
    ) -> None:
        self._require_workspace_id(workspace_id)
        updates: dict[str, Any] = {}
        if claim_text is not None:
            updates["claim_text"] = claim_text
        if topic is not None:
            updates["topic"] = topic
        if status is not None:
            updates["status"] = status
        if updates:
            await self._client.set_payload(
                collection_name=self._collection,
                payload=updates,
                points=[str(point_id)],
            )

    async def delete_point(
        self,
        *,
        point_id: uuid.UUID,
        workspace_id: uuid.UUID,
    ) -> None:
        self._require_workspace_id(workspace_id)
        await self._client.delete(
            collection_name=self._collection,
            points_selector=models.PointIdsList(points=[str(point_id)]),
        )
