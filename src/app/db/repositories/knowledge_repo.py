"""Workspace-scoped repository for canonical long-term knowledge entries."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.quality import KnowledgeEntry


class KnowledgeRepository:
    """Persists verified institutional knowledge synchronized with Qdrant."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_entry(
        self,
        *,
        workspace_id: uuid.UUID,
        source_session_id: uuid.UUID | None,
        topic: str,
        claim_text: str,
        confidence_score: float,
        qdrant_point_id: uuid.UUID,
        provenance_json: dict[str, Any],
        status: str = "active",
    ) -> KnowledgeEntry:
        row = KnowledgeEntry(
            workspace_id=workspace_id,
            source_session_id=source_session_id,
            topic=topic.strip(),
            claim_text=claim_text.strip(),
            confidence_score=Decimal(f"{confidence_score:.3f}"),
            status=status,
            qdrant_point_id=qdrant_point_id,
            provenance_json=provenance_json,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def get_entry(
        self, knowledge_id: uuid.UUID, *, workspace_id: uuid.UUID
    ) -> KnowledgeEntry | None:
        result = await self._session.execute(
            select(KnowledgeEntry).where(
                KnowledgeEntry.id == knowledge_id,
                KnowledgeEntry.workspace_id == workspace_id,
                KnowledgeEntry.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def list_entries(
        self,
        *,
        workspace_id: uuid.UUID,
        topic: str | None = None,
        status: str | None = "active",
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[KnowledgeEntry], int]:
        stmt = select(KnowledgeEntry).where(
            KnowledgeEntry.workspace_id == workspace_id,
            KnowledgeEntry.deleted_at.is_(None),
        )
        count_stmt = (
            select(func.count())
            .select_from(KnowledgeEntry)
            .where(
                KnowledgeEntry.workspace_id == workspace_id,
                KnowledgeEntry.deleted_at.is_(None),
            )
        )
        if topic is not None:
            stmt = stmt.where(KnowledgeEntry.topic == topic)
            count_stmt = count_stmt.where(KnowledgeEntry.topic == topic)
        if status is not None:
            stmt = stmt.where(KnowledgeEntry.status == status)
            count_stmt = count_stmt.where(KnowledgeEntry.status == status)
        if search:
            pattern = f"%{search.strip()}%"
            filter_expr = or_(
                KnowledgeEntry.topic.ilike(pattern),
                KnowledgeEntry.claim_text.ilike(pattern),
            )
            stmt = stmt.where(filter_expr)
            count_stmt = count_stmt.where(filter_expr)

        stmt = (
            stmt.order_by(KnowledgeEntry.verified_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return rows, total

    async def update_entry(
        self,
        entry: KnowledgeEntry,
        *,
        claim_text: str | None = None,
        topic: str | None = None,
        status: str | None = None,
    ) -> KnowledgeEntry:
        if claim_text is not None:
            entry.claim_text = claim_text.strip()
        if topic is not None:
            entry.topic = topic.strip()
        if status is not None:
            entry.status = status
        await self._session.flush()
        return entry

    async def soft_delete_entry(
        self, knowledge_id: uuid.UUID, *, workspace_id: uuid.UUID
    ) -> KnowledgeEntry | None:
        entry = await self.get_entry(knowledge_id, workspace_id=workspace_id)
        if entry is None:
            return None
        entry.deleted_at = datetime.now(UTC)
        entry.status = "archived"
        await self._session.flush()
        return entry
