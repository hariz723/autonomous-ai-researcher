"""Authentication, token rotation, and user management service."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
    ValidationAppError,
)
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.db.models.user import User
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.workspace_repo import WorkspaceRepository
from app.schemas.auth import (
    AdminUserUpdateRequest,
    LoginRequest,
    PaginatedUsersResponse,
    RegisterRequest,
    TokenPairResponse,
    UpdateProfileRequest,
    UserProfileResponse,
    UserResponse,
    WorkspaceSummary,
)


class AuthService:
    """Coordinates user registration, JWT login/refresh rotation, and RBAC user updates."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._users = UserRepository(session)
        self._workspaces = WorkspaceRepository(session)

    async def register(self, payload: RegisterRequest) -> UserResponse:
        if not self._settings.allow_self_registration:
            raise ForbiddenError("Self-registration is disabled by administrator policy.")

        existing = await self._users.get_by_email(payload.email)
        if existing is not None:
            raise ConflictError("An account with this email already exists.")

        user = await self._users.create(
            email=payload.email,
            full_name=payload.full_name,
            password_hash=hash_password(payload.password),
            role="researcher",
        )
        await self._workspaces.create_workspace_with_owner(
            name=f"{user.full_name}'s Workspace",
            slug=f"ws-{user.id.hex[:12]}",
            owner_id=user.id,
        )
        return UserResponse.model_validate(user)

    async def login(self, payload: LoginRequest) -> TokenPairResponse:
        user = await self._users.get_by_email(payload.email)
        if user is None or not verify_password(payload.password, user.password_hash):
            raise UnauthorizedError("Invalid email or password.")
        if not user.is_active:
            raise ForbiddenError("User account is inactive.")

        return await self._issue_token_pair(user)

    async def refresh(self, raw_refresh_token: str) -> TokenPairResponse:
        token_hash = hash_refresh_token(raw_refresh_token)
        stored = await self._users.get_refresh_token_by_hash(token_hash)
        if stored is None:
            raise UnauthorizedError("Invalid refresh token.")

        now = datetime.now(UTC)
        if stored.revoked_at is not None:
            # Refresh-token reuse detected: commit revocation before raising 401.
            await self._users.revoke_all_user_refresh_tokens(stored.user_id)
            await self._session.commit()
            raise UnauthorizedError("Refresh token has already been revoked.")
        if stored.expires_at <= now:
            await self._users.revoke_refresh_token(stored)
            await self._session.commit()
            raise UnauthorizedError("Refresh token has expired.")

        user = await self._users.get_by_id(stored.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("User account is unavailable.")

        await self._users.revoke_refresh_token(stored)
        return await self._issue_token_pair(user)

    async def logout(self, raw_refresh_token: str, user_id: uuid.UUID) -> None:
        token_hash = hash_refresh_token(raw_refresh_token)
        stored = await self._users.get_refresh_token_by_hash(token_hash)
        if stored is not None and stored.user_id == user_id:
            await self._users.revoke_refresh_token(stored)

    async def get_profile(self, user: User) -> UserProfileResponse:
        memberships = await self._workspaces.list_user_workspaces(user.id)
        workspaces = [
            WorkspaceSummary(
                id=ws.id,
                name=ws.name,
                slug=ws.slug,
                workspace_role=member.workspace_role,
            )
            for ws, member in memberships
        ]
        base = UserResponse.model_validate(user)
        return UserProfileResponse(**base.model_dump(), workspaces=workspaces)

    async def update_profile(self, user: User, payload: UpdateProfileRequest) -> UserResponse:
        updated = await self._users.update_user(user, full_name=payload.full_name)
        return UserResponse.model_validate(updated)

    async def list_users(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        role: str | None = None,
        is_active: bool | None = None,
    ) -> PaginatedUsersResponse:
        users, total = await self._users.list_users(
            page=page,
            page_size=page_size,
            role=role,
            is_active=is_active,
        )
        return PaginatedUsersResponse(
            items=[UserResponse.model_validate(u) for u in users],
            total=total,
            page=page,
            page_size=page_size,
            has_next=(page * page_size) < total,
        )

    async def admin_update_user(
        self,
        *,
        target_user_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        payload: AdminUserUpdateRequest,
    ) -> UserResponse:
        user = await self._users.get_by_id(target_user_id)
        if user is None:
            raise NotFoundError("Target user not found.")
        if target_user_id == actor_user_id and payload.is_active is False:
            raise ValidationAppError("Administrators cannot deactivate their own account.")

        updated = await self._users.update_user(
            user,
            role=payload.role,
            is_active=payload.is_active,
        )
        if payload.is_active is False:
            await self._users.revoke_all_user_refresh_tokens(updated.id)
        return UserResponse.model_validate(updated)

    async def _issue_token_pair(self, user: User) -> TokenPairResponse:
        access_token, expires_in = create_access_token(
            user_id=user.id,
            role=user.role,
            settings=self._settings,
        )
        raw_refresh = generate_refresh_token()
        expires_at = datetime.now(UTC) + timedelta(days=self._settings.refresh_token_expire_days)
        await self._users.store_refresh_token(
            user_id=user.id,
            token_hash=hash_refresh_token(raw_refresh),
            expires_at=expires_at,
        )
        return TokenPairResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=expires_in,
            user=UserResponse.model_validate(user),
        )
