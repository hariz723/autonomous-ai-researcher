"""Workspace and workspace membership repository."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import Workspace, WorkspaceMember


class WorkspaceRepository:
    """Encapsulates persistence operations for workspaces and memberships."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_workspace_with_owner(
        self,
        *,
        name: str,
        slug: str,
        owner_id: uuid.UUID,
    ) -> Workspace:
        workspace = Workspace(name=name, slug=slug, owner_id=owner_id)
        self._session.add(workspace)
        await self._session.flush()

        membership = WorkspaceMember(
            workspace_id=workspace.id,
            user_id=owner_id,
            workspace_role="owner",
        )
        self._session.add(membership)
        await self._session.flush()
        return workspace

    async def get_membership(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> WorkspaceMember | None:
        result = await self._session.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_user_workspaces(
        self, user_id: uuid.UUID
    ) -> list[tuple[Workspace, WorkspaceMember]]:
        result = await self._session.execute(
            select(Workspace, WorkspaceMember)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(WorkspaceMember.user_id == user_id)
            .order_by(Workspace.created_at.asc())
        )
        return [(row[0], row[1]) for row in result.all()]
