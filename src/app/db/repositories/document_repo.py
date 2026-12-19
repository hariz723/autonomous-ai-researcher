"""Workspace-scoped repository for document metadata, deduplication, and versioning."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.document import Document


class DocumentRepository:
    """Encapsulates workspace-isolated SQLAlchemy operations on Document records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find_active_by_hash(
        self,
        *,
        workspace_id: uuid.UUID,
        sha256_hash: str,
        visibility: str,
        owner_id: uuid.UUID,
    ) -> Document | None:
        """Find an active non-failed document with matching SHA-256 in the same visibility scope."""
        stmt = select(Document).where(
            Document.workspace_id == workspace_id,
            Document.sha256_hash == sha256_hash,
            Document.visibility == visibility,
            Document.deleted_at.is_(None),
            Document.status != "failed",
        )
        if visibility == "private":
            stmt = stmt.where(Document.uploaded_by == owner_id)
        stmt = stmt.order_by(Document.created_at.desc()).limit(1)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_latest_in_family(
        self,
        *,
        workspace_id: uuid.UUID,
        document_family_id: uuid.UUID,
    ) -> Document | None:
        """Return the highest-version active document in a document family."""
        result = await self._session.execute(
            select(Document)
            .where(
                Document.workspace_id == workspace_id,
                Document.document_family_id == document_family_id,
                Document.deleted_at.is_(None),
            )
            .order_by(Document.version_number.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def create_document(
        self,
        *,
        document_id: uuid.UUID | None = None,
        workspace_id: uuid.UUID,
        uploaded_by: uuid.UUID,
        document_family_id: uuid.UUID,
        version_number: int,
        is_latest: bool,
        visibility: str,
        filename: str,
        mime_type: str,
        sha256_hash: str,
        storage_key: str,
        file_size_bytes: int,
        status: str = "uploaded",
    ) -> Document:
        row = Document(
            id=document_id or uuid.uuid4(),
            workspace_id=workspace_id,
            uploaded_by=uploaded_by,
            document_family_id=document_family_id,
            version_number=version_number,
            is_latest=is_latest,
            visibility=visibility,
            filename=filename,
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            storage_key=storage_key,
            file_size_bytes=file_size_bytes,
            status=status,
            chunk_count=0,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def get_document(
        self,
        document_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
    ) -> Document | None:
        result = await self._session.execute(
            select(Document).where(
                Document.id == document_id,
                Document.workspace_id == workspace_id,
                Document.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def list_documents(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        status: str | None = None,
        search: str | None = None,
        only_latest: bool = True,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Document], int]:
        acl_expr = or_(
            Document.visibility == "workspace",
            and_(Document.visibility == "private", Document.uploaded_by == user_id),
        )
        conditions = [
            Document.workspace_id == workspace_id,
            Document.deleted_at.is_(None),
            acl_expr,
        ]
        if only_latest:
            conditions.append(Document.is_latest.is_(True))
        if status is not None:
            conditions.append(Document.status == status)
        if search and search.strip():
            conditions.append(Document.filename.ilike(f"%{search.strip()}%"))

        stmt = (
            select(Document)
            .where(*conditions)
            .order_by(Document.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        count_stmt = select(func.count()).select_from(Document).where(*conditions)
        rows = list((await self._session.execute(stmt)).scalars().all())
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return rows, total

    async def update_ingestion_status(
        self,
        document_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
        status: str,
        chunk_count: int | None = None,
        error_message: str | None = None,
    ) -> Document | None:
        doc = await self.get_document(document_id, workspace_id=workspace_id)
        if doc is None:
            return None
        doc.status = status
        if chunk_count is not None:
            doc.chunk_count = chunk_count
        doc.error_message = error_message
        await self._session.flush()
        return doc

    async def mark_family_previous_not_latest(
        self,
        *,
        workspace_id: uuid.UUID,
        document_family_id: uuid.UUID,
        exclude_document_id: uuid.UUID,
    ) -> list[uuid.UUID]:
        """Set is_latest=False on prior versions in a family and return their IDs."""
        stmt = (
            update(Document)
            .where(
                Document.workspace_id == workspace_id,
                Document.document_family_id == document_family_id,
                Document.id != exclude_document_id,
                Document.is_latest.is_(True),
                Document.deleted_at.is_(None),
            )
            .values(is_latest=False)
            .returning(Document.id)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def soft_delete(
        self,
        document_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
    ) -> Document | None:
        doc = await self.get_document(document_id, workspace_id=workspace_id)
        if doc is None:
            return None
        doc.deleted_at = datetime.now(UTC)
        doc.is_latest = False
        await self._session.flush()
        return doc
