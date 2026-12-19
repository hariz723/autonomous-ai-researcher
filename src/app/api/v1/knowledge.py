"""Long-Term Knowledge Explorer endpoints (/api/v1/knowledge)."""

import uuid
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    WorkspaceContext,
    get_db_session,
    get_knowledge_service,
    get_workspace_context,
    require_roles,
)
from app.db.models.quality import KnowledgeEntry
from app.db.models.user import User
from app.db.repositories.knowledge_repo import KnowledgeRepository
from app.schemas.knowledge import (
    KnowledgeEntryResponse,
    KnowledgeStatus,
    PaginatedKnowledgeResponse,
    UpdateKnowledgeRequest,
)
from app.services.knowledge_service import KnowledgeService

router = APIRouter(prefix="/knowledge", tags=["Long-Term Knowledge"])


def _to_response(entry: KnowledgeEntry) -> KnowledgeEntryResponse:
    return KnowledgeEntryResponse(
        id=entry.id,
        workspace_id=entry.workspace_id,
        source_session_id=entry.source_session_id,
        topic=entry.topic,
        claim_text=entry.claim_text,
        confidence_score=float(entry.confidence_score),
        status=cast(KnowledgeStatus, entry.status),
        qdrant_point_id=entry.qdrant_point_id,
        provenance_json=entry.provenance_json,
        verified_at=entry.verified_at,
    )


@router.get(
    "",
    response_model=PaginatedKnowledgeResponse,
    status_code=status.HTTP_200_OK,
)
async def list_knowledge(
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    query: Annotated[str | None, Query(max_length=200)] = None,
    topic: Annotated[str | None, Query(max_length=255)] = None,
    entry_status: Annotated[KnowledgeStatus | None, Query(alias="status")] = "active",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedKnowledgeResponse:
    """List verified workspace knowledge entries with search, topic, and status filters."""
    rows, total = await KnowledgeRepository(session).list_entries(
        workspace_id=workspace_ctx.workspace.id,
        topic=topic,
        status=entry_status,
        search=query,
        page=page,
        page_size=page_size,
    )
    return PaginatedKnowledgeResponse(
        items=[_to_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        has_next=(page * page_size) < total,
    )


@router.patch(
    "/{knowledge_id}",
    response_model=KnowledgeEntryResponse,
    status_code=status.HTTP_200_OK,
)
async def update_knowledge(
    knowledge_id: uuid.UUID,
    payload: UpdateKnowledgeRequest,
    _role_user: Annotated[User, Depends(require_roles("reviewer", "admin"))],
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> KnowledgeEntryResponse:
    """Update a verified knowledge entry in PostgreSQL and re-sync Qdrant."""
    updated = await service.update_knowledge_entry(
        workspace_id=workspace_ctx.workspace.id,
        knowledge_id=knowledge_id,
        claim_text=payload.claim_text,
        topic=payload.topic,
        status=payload.status,
    )
    await session.commit()
    return _to_response(updated)


@router.delete("/{knowledge_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_knowledge(
    knowledge_id: uuid.UUID,
    _role_user: Annotated[User, Depends(require_roles("reviewer", "admin"))],
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Soft-delete a knowledge entry in PostgreSQL and remove its Qdrant vector."""
    await service.delete_knowledge_entry(
        workspace_id=workspace_ctx.workspace.id,
        knowledge_id=knowledge_id,
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
