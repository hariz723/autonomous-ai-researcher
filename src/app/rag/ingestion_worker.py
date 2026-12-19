"""Asynchronous RAG document ingestion worker consuming Redis queue:ingestion."""

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import structlog
from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cache.coordination import INGESTION_QUEUE, RedisCoordinator
from app.cache.redis_client import RedisManager
from app.core.config import Settings, get_settings
from app.db.repositories.document_repo import DocumentRepository
from app.db.session import DatabaseManager
from app.memory.qdrant_collections import DocumentChunkVectorStore, QdrantCollectionManager
from app.rag.chunker import StructureAwareChunker
from app.rag.cleaner import clean_extracted_document
from app.rag.extractors import ExtractionError, extract_document
from app.rag.sparse import SparseBM25Encoder
from app.rag.storage import StorageBackend, build_storage_backend
from app.services.knowledge_service import EmbeddingProvider, OllamaEmbeddingClient

logger = structlog.get_logger(__name__)
SessionFactory = async_sessionmaker[AsyncSession] | Callable[[], Any]


class IngestionWorker:
    """Processes uploaded documents into cleaned, chunked, embedded Qdrant hybrid vectors."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory,
        settings: Settings,
        storage: StorageBackend,
        chunk_store: DocumentChunkVectorStore,
        embedder: EmbeddingProvider,
        redis_coordinator: RedisCoordinator | None = None,
        sparse_encoder: SparseBM25Encoder | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._storage = storage
        self._chunk_store = chunk_store
        self._embedder = embedder
        self._redis = redis_coordinator
        self._sparse = sparse_encoder or SparseBM25Encoder()
        self._chunker = StructureAwareChunker(
            chunk_size_tokens=settings.rag_chunk_size_tokens,
            chunk_overlap_tokens=settings.rag_chunk_overlap_tokens,
            min_chunk_chars=settings.rag_min_chunk_chars,
            max_chunks_per_doc=settings.rag_max_chunks_per_doc,
        )

    async def process_document(
        self,
        *,
        document_id: uuid.UUID,
        workspace_id: uuid.UUID,
    ) -> bool:
        """Ingest a single document from StorageBackend into Qdrant and update Postgres status."""
        async with self._session_factory() as db:
            repo = DocumentRepository(db)
            doc = await repo.get_document(document_id, workspace_id=workspace_id)
            if doc is None:
                logger.warning(
                    "ingestion_document_missing",
                    document_id=str(document_id),
                    workspace_id=str(workspace_id),
                )
                return False

            await repo.update_ingestion_status(
                document_id,
                workspace_id=workspace_id,
                status="processing",
                error_message=None,
            )
            await db.commit()

            storage_key = doc.storage_key
            mime_type = doc.mime_type
            filename = doc.filename
            owner_id = doc.uploaded_by
            visibility = doc.visibility
            family_id = doc.document_family_id
            version_number = doc.version_number

        try:
            raw_bytes = self._storage.read_bytes(storage_key)
            extracted = extract_document(
                raw_bytes,
                mime_type=mime_type,
                filename=filename,
                max_pages=self._settings.max_ingest_pages,
            )
            cleaned = clean_extracted_document(extracted)
            if cleaned.printable_chars < 30:
                raise ExtractionError("No extractable text found; OCR is not enabled in v1")

            chunks = self._chunker.chunk_document(
                cleaned,
                workspace_id=workspace_id,
                owner_id=owner_id,
                visibility=visibility,
                document_id=document_id,
                document_family_id=family_id,
                version_number=version_number,
                is_latest=True,
                embedding_model=self._embedder.model_name,
            )
            if not chunks:
                raise ExtractionError("No chunks produced after document cleaning.")

            texts = [c.text for c in chunks]
            dense_vectors = await self._embedder.embed_documents(texts)
            sparse_vectors = self._sparse.encode_batch(texts)

            await self._chunk_store.upsert_chunks(
                chunks=chunks,
                dense_vectors=dense_vectors,
                sparse_vectors=sparse_vectors,
            )

            async with self._session_factory() as db:
                repo = DocumentRepository(db)
                if version_number > 1:
                    superseded_ids = await repo.mark_family_previous_not_latest(
                        workspace_id=workspace_id,
                        document_family_id=family_id,
                        exclude_document_id=document_id,
                    )
                    for old_id in superseded_ids:
                        await self._chunk_store.set_document_latest(
                            document_id=old_id,
                            workspace_id=workspace_id,
                            is_latest=False,
                        )
                await repo.update_ingestion_status(
                    document_id,
                    workspace_id=workspace_id,
                    status="indexed",
                    chunk_count=len(chunks),
                    error_message=None,
                )
                await db.commit()

            logger.info(
                "document_indexed",
                document_id=str(document_id),
                workspace_id=str(workspace_id),
                chunk_count=len(chunks),
            )
            return True

        except Exception as exc:
            err_msg = str(exc)[:1000]
            logger.warning(
                "document_ingestion_failed",
                document_id=str(document_id),
                workspace_id=str(workspace_id),
                error=err_msg,
            )
            async with self._session_factory() as db:
                repo = DocumentRepository(db)
                await repo.update_ingestion_status(
                    document_id,
                    workspace_id=workspace_id,
                    status="failed",
                    chunk_count=0,
                    error_message=err_msg,
                )
                await db.commit()
            return False

    async def run_once(self, *, timeout_seconds: int = 2) -> bool:
        """Pop and process at most one ingestion job from Redis queue:ingestion."""
        if self._redis is None:
            raise RuntimeError("RedisCoordinator is required for run_once.")
        job = await self._redis.dequeue_job(INGESTION_QUEUE, timeout_seconds=timeout_seconds)
        if job is None:
            return False
        try:
            doc_id = uuid.UUID(str(job["document_id"]))
            ws_id = uuid.UUID(str(job["workspace_id"]))
        except (KeyError, ValueError) as exc:
            await self._redis.move_to_dlq(job, reason=f"Malformed ingestion payload: {exc}")
            return False

        ok = await self.process_document(document_id=doc_id, workspace_id=ws_id)
        if not ok:
            await self._redis.move_to_dlq(job, reason="Document ingestion failed.")
        return ok

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        """Continuously consume queue:ingestion until stop_event is set."""
        while stop_event is None or not stop_event.is_set():
            try:
                await self.run_once(timeout_seconds=2)
            except Exception as exc:
                logger.exception("ingestion_worker_loop_error", error=str(exc))
                await asyncio.sleep(1.0)


async def _main() -> None:
    settings = get_settings()
    db_mgr = DatabaseManager(settings)
    redis_mgr = RedisManager(settings)
    qdrant = AsyncQdrantClient(url=settings.qdrant_url, check_compatibility=False)
    try:
        embedder = OllamaEmbeddingClient(settings)
        if settings.verify_embedding_dim_on_startup:
            await embedder.verify_dimensions()
        await QdrantCollectionManager(
            qdrant,
            chunks_collection=settings.qdrant_chunks_collection,
            knowledge_collection=settings.qdrant_knowledge_collection,
        ).ensure_chunks_alias(
            embedding_dim=settings.ollama_embedding_dim,
            embedding_model=settings.ollama_embedding_model,
        )
        worker = IngestionWorker(
            session_factory=db_mgr.session_factory,
            settings=settings,
            storage=build_storage_backend(settings),
            chunk_store=DocumentChunkVectorStore(
                qdrant, collection_name=settings.qdrant_chunks_collection
            ),
            embedder=embedder,
            redis_coordinator=RedisCoordinator(
                redis_mgr.client,
                status_ttl_seconds=settings.redis_status_ttl_seconds,
                lock_ttl_seconds=settings.redis_lock_ttl_seconds,
            ),
        )
        await worker.run_forever()
    finally:
        await qdrant.close()
        await redis_mgr.close()
        await db_mgr.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
