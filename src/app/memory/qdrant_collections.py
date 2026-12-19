"""Qdrant collection bootstrap and workspace-isolated long-term knowledge vector store."""

import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models

from app.core.exceptions import ForbiddenError, ValidationAppError
from app.rag.chunker import DocumentChunk
from app.rag.sparse import SparseVectorData

NAMESPACE_RAG = uuid.UUID("7f3b5f84-5b8d-4f63-9c2a-32a8c28e5001")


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

    async def ensure_chunks_alias(
        self,
        *,
        embedding_dim: int,
        embedding_model: str,
        version: int = 1,
    ) -> str:
        """Ensure document_chunks resolves to a collection with matching dense vector size."""
        alias_name = self._chunks_collection
        exists_direct = await self._client.collection_exists(alias_name)
        if exists_direct:
            info = await self._client.get_collection(alias_name)
            dense_cfg = info.config.params.vectors
            current_dim = (
                dense_cfg["dense"].size
                if isinstance(dense_cfg, dict) and "dense" in dense_cfg
                else None
            )
            if current_dim == embedding_dim:
                await self._ensure_collection(
                    name=alias_name,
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
                return alias_name

        safe_model = re.sub(r"[^a-z0-9]+", "_", embedding_model.lower()).strip("_") or "embed"
        physical_name = f"{alias_name}_v{version}_{safe_model}_{embedding_dim}"
        await self._ensure_collection(
            name=physical_name,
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
        aliases_resp = await self._client.get_aliases()
        already_aliased = any(
            al.alias_name == alias_name and al.collection_name == physical_name
            for al in aliases_resp.aliases
        )
        if not already_aliased and not exists_direct:
            await self._client.update_collection_aliases(
                change_aliases_operations=[
                    models.CreateAliasOperation(
                        create_alias=models.CreateAlias(
                            collection_name=physical_name,
                            alias_name=alias_name,
                        )
                    )
                ]
            )
        return physical_name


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


@dataclass(frozen=True)
class DocumentChunkHit:
    """Ranked document chunk match retrieved from Qdrant hybrid/dense search."""

    point_id: str
    document_id: str
    document_family_id: str
    version_number: int
    is_latest: bool
    source_title: str
    chunk_index: int
    page_number: int | None
    section_heading: str | None
    content_hash: str
    text: str
    score: float
    ingested_at: str


class DocumentChunkVectorStore:
    """Tenant-isolated Qdrant dense + sparse BM25-IDF store for document chunks."""

    def __init__(
        self,
        client: AsyncQdrantClient,
        *,
        collection_name: str = "document_chunks",
    ) -> None:
        self._client = client
        self._collection = collection_name

    @staticmethod
    def deterministic_point_id(document_id: uuid.UUID | str, chunk_index: int) -> str:
        """Compute deterministic UUID5 point ID for idempotent chunk upserts."""
        return str(uuid.uuid5(NAMESPACE_RAG, f"{document_id}:{chunk_index}"))

    @staticmethod
    def build_acl_filter(
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        only_latest: bool = True,
        attached_document_ids: Sequence[uuid.UUID] | None = None,
        pinned_document_ids: Sequence[uuid.UUID] | None = None,
    ) -> models.Filter:
        """Build mandatory server-enforced workspace, visibility, version, and attachment Filter."""
        must_conditions: list[models.Condition] = [
            models.FieldCondition(
                key="workspace_id",
                match=models.MatchValue(value=str(workspace_id)),
            ),
            models.Filter(
                should=[
                    models.FieldCondition(
                        key="visibility",
                        match=models.MatchValue(value="workspace"),
                    ),
                    models.Filter(
                        must=[
                            models.FieldCondition(
                                key="visibility",
                                match=models.MatchValue(value="private"),
                            ),
                            models.FieldCondition(
                                key="owner_id",
                                match=models.MatchValue(value=str(user_id)),
                            ),
                        ]
                    ),
                ]
            ),
        ]

        if pinned_document_ids:
            must_conditions.append(
                models.FieldCondition(
                    key="document_id",
                    match=models.MatchAny(any=[str(d) for d in pinned_document_ids]),
                )
            )
        else:
            if only_latest:
                must_conditions.append(
                    models.FieldCondition(
                        key="is_latest",
                        match=models.MatchValue(value=True),
                    )
                )
            if attached_document_ids:
                must_conditions.append(
                    models.FieldCondition(
                        key="document_id",
                        match=models.MatchAny(any=[str(d) for d in attached_document_ids]),
                    )
                )

        return models.Filter(must=must_conditions)

    async def upsert_chunks(
        self,
        *,
        chunks: Sequence[DocumentChunk],
        dense_vectors: Sequence[list[float]],
        sparse_vectors: Sequence[SparseVectorData],
    ) -> int:
        """Upsert chunk points with dense + sparse vectors and full metadata payload."""
        if not chunks:
            return 0
        points: list[models.PointStruct] = []
        for chunk, dense, sparse in zip(chunks, dense_vectors, sparse_vectors, strict=True):
            point_id = self.deterministic_point_id(
                chunk.metadata.document_id,
                chunk.metadata.chunk_index,
            )
            vectors: dict[str, Any] = {"dense": dense}
            if sparse.indices:
                vectors["sparse"] = models.SparseVector(
                    indices=sparse.indices,
                    values=sparse.values,
                )
            points.append(
                models.PointStruct(
                    id=point_id,
                    vector=vectors,
                    payload=chunk.metadata.to_payload(chunk.text),
                )
            )
        # Batch upserts in slices of 128 to keep payloads bounded
        for idx in range(0, len(points), 128):
            await self._client.upsert(
                collection_name=self._collection,
                points=points[idx : idx + 128],
            )
        return len(points)

    @staticmethod
    def _point_to_hit(point: models.ScoredPoint | models.Record, score: float) -> DocumentChunkHit:
        payload = dict(point.payload or {})
        raw_page = payload.get("page_number")
        return DocumentChunkHit(
            point_id=str(point.id),
            document_id=str(payload.get("document_id", "")),
            document_family_id=str(payload.get("document_family_id", "")),
            version_number=int(payload.get("version_number", 1)),
            is_latest=bool(payload.get("is_latest", True)),
            source_title=str(payload.get("source_title") or payload.get("filename") or "document"),
            chunk_index=int(payload.get("chunk_index", 0)),
            page_number=int(raw_page) if raw_page is not None else None,
            section_heading=(
                str(payload["section_heading"]) if payload.get("section_heading") else None
            ),
            content_hash=str(payload.get("content_hash", "")),
            text=str(payload.get("text") or payload.get("chunk_text") or ""),
            score=round(float(score), 6),
            ingested_at=str(payload.get("ingested_at", "")),
        )

    async def hybrid_search(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        dense_query: list[float],
        sparse_query: SparseVectorData | None = None,
        limit: int = 30,
        min_score: float | None = None,
        only_latest: bool = True,
        attached_document_ids: Sequence[uuid.UUID] | None = None,
        pinned_document_ids: Sequence[uuid.UUID] | None = None,
    ) -> list[DocumentChunkHit]:
        """Run Qdrant RRF hybrid search (dense + sparse BM25-IDF) or dense fallback."""
        acl_filter = self.build_acl_filter(
            workspace_id=workspace_id,
            user_id=user_id,
            only_latest=only_latest,
            attached_document_ids=attached_document_ids,
            pinned_document_ids=pinned_document_ids,
        )

        if sparse_query is not None and sparse_query.indices:
            response = await self._client.query_points(
                collection_name=self._collection,
                prefetch=[
                    models.Prefetch(
                        query=dense_query,
                        using="dense",
                        filter=acl_filter,
                        limit=limit,
                    ),
                    models.Prefetch(
                        query=models.SparseVector(
                            indices=sparse_query.indices,
                            values=sparse_query.values,
                        ),
                        using="sparse",
                        filter=acl_filter,
                        limit=limit,
                    ),
                ],
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                limit=limit,
                with_payload=True,
            )
            return [self._point_to_hit(pt, float(pt.score)) for pt in response.points]

        return await self.dense_search(
            workspace_id=workspace_id,
            user_id=user_id,
            dense_query=dense_query,
            limit=limit,
            min_score=min_score,
            only_latest=only_latest,
            attached_document_ids=attached_document_ids,
            pinned_document_ids=pinned_document_ids,
        )

    async def dense_search(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        dense_query: list[float],
        limit: int = 30,
        min_score: float | None = None,
        only_latest: bool = True,
        attached_document_ids: Sequence[uuid.UUID] | None = None,
        pinned_document_ids: Sequence[uuid.UUID] | None = None,
    ) -> list[DocumentChunkHit]:
        """Run dense cosine similarity search with strict ACL filtering."""
        acl_filter = self.build_acl_filter(
            workspace_id=workspace_id,
            user_id=user_id,
            only_latest=only_latest,
            attached_document_ids=attached_document_ids,
            pinned_document_ids=pinned_document_ids,
        )
        response = await self._client.query_points(
            collection_name=self._collection,
            query=dense_query,
            using="dense",
            query_filter=acl_filter,
            limit=limit,
            score_threshold=min_score,
            with_payload=True,
        )
        return [self._point_to_hit(pt, float(pt.score)) for pt in response.points]

    async def fetch_neighbors(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        doc_chunk_pairs: Sequence[tuple[str, int]],
    ) -> dict[tuple[str, int], DocumentChunkHit]:
        """Fetch specific adjacent chunks (document_id, chunk_index) safely with ACL enforcement."""
        if not doc_chunk_pairs:
            return {}
        point_ids = [
            self.deterministic_point_id(doc_id, idx)
            for doc_id, idx in doc_chunk_pairs
            if idx >= 0
        ]
        if not point_ids:
            return {}

        records = await self._client.retrieve(
            collection_name=self._collection,
            ids=list(dict.fromkeys(point_ids)),
            with_payload=True,
        )
        neighbors: dict[tuple[str, int], DocumentChunkHit] = {}
        ws_str = str(workspace_id)
        uid_str = str(user_id)
        for rec in records:
            payload = dict(rec.payload or {})
            if str(payload.get("workspace_id", "")) != ws_str:
                continue
            vis = str(payload.get("visibility", "workspace"))
            if vis == "private" and str(payload.get("owner_id", "")) != uid_str:
                continue
            hit = self._point_to_hit(rec, 0.0)
            neighbors[(hit.document_id, hit.chunk_index)] = hit
        return neighbors

    async def set_document_latest(
        self,
        *,
        document_id: uuid.UUID,
        workspace_id: uuid.UUID,
        is_latest: bool,
    ) -> None:
        """Update is_latest payload flag across all points of a document."""
        await self._client.set_payload(
            collection_name=self._collection,
            payload={"is_latest": is_latest},
            points=models.Filter(
                must=[
                    models.FieldCondition(
                        key="workspace_id",
                        match=models.MatchValue(value=str(workspace_id)),
                    ),
                    models.FieldCondition(
                        key="document_id",
                        match=models.MatchValue(value=str(document_id)),
                    ),
                ]
            ),
        )

    async def delete_document_vectors(
        self,
        *,
        document_id: uuid.UUID,
        workspace_id: uuid.UUID,
    ) -> None:
        """Remove all Qdrant chunk points belonging to a workspace document."""
        await self._client.delete(
            collection_name=self._collection,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="workspace_id",
                            match=models.MatchValue(value=str(workspace_id)),
                        ),
                        models.FieldCondition(
                            key="document_id",
                            match=models.MatchValue(value=str(document_id)),
                        ),
                    ]
                )
            ),
        )
