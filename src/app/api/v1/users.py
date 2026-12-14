"""Self-service user profile and admin user management endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_auth_service, get_current_user, require_roles
from app.db.models.user import User
from app.schemas.auth import (
    AdminUserUpdateRequest,
    PaginatedUsersResponse,
    UpdateProfileRequest,
    UserProfileResponse,
    UserResponse,
    UserRole,
)
from app.services.auth_service import AuthService

router = APIRouter(tags=["Users & Admin"])


@router.get("/users/me", response_model=UserProfileResponse, status_code=status.HTTP_200_OK)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> UserProfileResponse:
    """Return the authenticated user's profile and workspace memberships."""
    return await service.get_profile(current_user)


@router.patch("/users/me", response_model=UserResponse, status_code=status.HTTP_200_OK)
async def update_me(
    payload: UpdateProfileRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> UserResponse:
    """Update the authenticated user's own display name."""
    return await service.update_profile(current_user, payload)


@router.get(
    "/admin/users",
    response_model=PaginatedUsersResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_list_users(
    _admin: Annotated[User, Depends(require_roles("admin"))],
    service: Annotated[AuthService, Depends(get_auth_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    role: UserRole | None = None,
    is_active: bool | None = None,
) -> PaginatedUsersResponse:
    """List users with optional role/active filtering (admin only)."""
    return await service.list_users(page=page, page_size=page_size, role=role, is_active=is_active)


@router.patch(
    "/admin/users/{user_id}",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_update_user(
    user_id: uuid.UUID,
    payload: AdminUserUpdateRequest,
    admin_user: Annotated[User, Depends(require_roles("admin"))],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> UserResponse:
    """Update a user's RBAC role or active status (admin only)."""
    return await service.admin_update_user(
        target_user_id=user_id,
        actor_user_id=admin_user.id,
        payload=payload,
    )
