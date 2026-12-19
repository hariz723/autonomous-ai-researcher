"""Document upload, deduplication, versioning, ACL enforcement, and deletion service."""

import uuid
from dataclasses import dataclass
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.coordination import INGESTION_QUEUE, RedisCoordinator
from app.core.config import Settings
from app.core.exceptions import ForbiddenError, NotFoundError
from app.db.models.document import Document
from app.db.models.user import User
from app.db.repositories.document_repo import DocumentRepository
from app.memory.qdrant_collections import DocumentChunkVectorStore
from app.rag.storage import (
    StorageBackend,
    build_storage_key,
    compute_sha256,
    resolve_document_mime,
    sanitize_upload_filename,
    validate_document_magic_bytes,
    validate_upload_size,
)
from app.schemas.document import (
    DocumentResponse,
    DocumentStatus,
    DocumentVisibility,
    PaginatedDocumentsResponse,
)


@dataclass(frozen=True)
class UploadOutcome:
    """Result of uploading a document (distinguishing new vs deduplicated)."""

    document: DocumentResponse
    deduplicated: bool


def _to_document_response(doc: Document, *, deduplicated: bool = False) -> DocumentResponse:
    return DocumentResponse(
        id=doc.id,
        workspace_id=doc.workspace_id,
        uploaded_by=doc.uploaded_by,
        document_family_id=doc.document_family_id,
        version_number=doc.version_number,
        is_latest=doc.is_latest,
        visibility=cast(DocumentVisibility, doc.visibility),
        filename=doc.filename,
        mime_type=doc.mime_type,
        sha256_hash=doc.sha256_hash,
        file_size_bytes=doc.file_size_bytes,
        status=cast(DocumentStatus, doc.status),
        chunk_count=doc.chunk_count,
        error_message=doc.error_message,
        deduplicated=deduplicated,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


class DocumentService:
    """Handles document upload validation, deduplication, versioning, and cleanup."""

    def __init__(
        self,
        *,
        db_session: AsyncSession,
        settings: Settings,
        storage: StorageBackend,
        chunk_store: DocumentChunkVectorStore,
        redis_coordinator: RedisCoordinator | None = None,
    ) -> None:
        self._db = db_session
        self._repo = DocumentRepository(db_session)
        self._settings = settings
        self._storage = storage
        self._chunk_store = chunk_store
        self._redis = redis_coordinator

    async def upload_document(
        self,
        *,
        workspace_id: uuid.UUID,
        user: User,
        filename: str,
        raw_bytes: bytes,
        content_type: str | None = None,
        visibility: DocumentVisibility = "workspace",
        document_family_id: uuid.UUID | None = None,
        correlation_id: str | None = None,
    ) -> UploadOutcome:
        """Validate, deduplicate/version, persist bytes & metadata, commit, and enqueue."""
        validate_upload_size(raw_bytes, max_upload_size_mb=self._settings.max_upload_size_mb)
        clean_name = sanitize_upload_filename(filename)
        mime_type = resolve_document_mime(filename=clean_name, declared_mime=content_type)
        validate_document_magic_bytes(raw_bytes, mime_type)
        sha256_hex = compute_sha256(raw_bytes)

        if document_family_id is None:
            existing = await self._repo.find_active_by_hash(
                workspace_id=workspace_id,
                sha256_hash=sha256_hex,
                visibility=visibility,
                owner_id=user.id,
            )
            if existing is not None:
                return UploadOutcome(
                    document=_to_document_response(existing, deduplicated=True),
                    deduplicated=True,
                )
            family_id = uuid.uuid4()
            version_number = 1
        else:
            latest = await self._repo.get_latest_in_family(
                workspace_id=workspace_id,
                document_family_id=document_family_id,
            )
            if latest is None:
                raise NotFoundError("Document family not found in active workspace.")
            if (
                latest.visibility == "private"
                and latest.uploaded_by != user.id
                and user.role != "admin"
            ):
                raise ForbiddenError("Cannot add a version to another user's private document.")
            if latest.sha256_hash == sha256_hex and latest.status != "failed":
                return UploadOutcome(
                    document=_to_document_response(latest, deduplicated=True),
                    deduplicated=True,
                )
            family_id = document_family_id
            version_number = latest.version_number + 1

        doc_id = uuid.uuid4()
        storage_key = build_storage_key(workspace_id, doc_id, clean_name)
        self._storage.save_bytes(storage_key, raw_bytes)

        try:
            doc = await self._repo.create_document(
                document_id=doc_id,
                workspace_id=workspace_id,
                uploaded_by=user.id,
                document_family_id=family_id,
                version_number=version_number,
                is_latest=True,
                visibility=visibility,
                filename=clean_name,
                mime_type=mime_type,
                sha256_hash=sha256_hex,
                storage_key=storage_key,
                file_size_bytes=len(raw_bytes),
                status="uploaded",
            )
            # Commit Postgres record BEFORE pushing job to Redis so worker never sees missing row
            await self._db.commit()
        except Exception:
            self._storage.delete(storage_key)
            raise

        if self._redis is not None:
            await self._redis.enqueue_job(
                INGESTION_QUEUE,
                {
                    "job_type": "ingest_document",
                    "document_id": str(doc.id),
                    "workspace_id": str(workspace_id),
                    "storage_key": storage_key,
                    "correlation_id": correlation_id,
                },
            )

        return UploadOutcome(
            document=_to_document_response(doc, deduplicated=False),
            deduplicated=False,
        )

    async def list_documents(
        self,
        *,
        workspace_id: uuid.UUID,
        user: User,
        status: str | None = None,
        search: str | None = None,
        only_latest: bool = True,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginatedDocumentsResponse:
        rows, total = await self._repo.list_documents(
            workspace_id=workspace_id,
            user_id=user.id,
            status=status,
            search=search,
            only_latest=only_latest,
            page=page,
            page_size=page_size,
        )
        return PaginatedDocumentsResponse(
            items=[_to_document_response(row) for row in rows],
            total=total,
            page=page,
            page_size=page_size,
            has_next=(page * page_size) < total,
        )

    async def get_document(
        self,
        *,
        document_id: uuid.UUID,
        workspace_id: uuid.UUID,
        user: User,
    ) -> DocumentResponse:
        doc = await self._repo.get_document(document_id, workspace_id=workspace_id)
        if doc is None:
            raise NotFoundError("Document not found in workspace.")
        if doc.visibility == "private" and doc.uploaded_by != user.id and user.role != "admin":
            raise ForbiddenError("Private document access denied.")
        return _to_document_response(doc)

    async def delete_document(
        self,
        *,
        document_id: uuid.UUID,
        workspace_id: uuid.UUID,
        user: User,
    ) -> None:
        doc = await self._repo.get_document(document_id, workspace_id=workspace_id)
        if doc is None:
            raise NotFoundError("Document not found in workspace.")
        if doc.uploaded_by != user.id and user.role != "admin":
            raise ForbiddenError("Only the document owner or an admin can delete this document.")

        await self._repo.soft_delete(document_id, workspace_id=workspace_id)
        await self._db.commit()
        await self._chunk_store.delete_document_vectors(
            document_id=document_id,
            workspace_id=workspace_id,
        )
        self._storage.delete(doc.storage_key)
