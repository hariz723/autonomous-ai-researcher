"""Pydantic v2 schemas for authentication, user profiles, and admin user management."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

UserRole = Literal["researcher", "reviewer", "admin"]


class WorkspaceSummary(BaseModel):
    """Workspace summary returned in user profiles."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    workspace_role: str


class UserResponse(BaseModel):
    """Public user representation (never exposes password_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str
    role: UserRole
    is_active: bool
    created_at: datetime


class UserProfileResponse(UserResponse):
    """Authenticated user profile with workspace memberships."""

    workspaces: list[WorkspaceSummary]


class RegisterRequest(BaseModel):
    """Account self-registration payload."""

    email: EmailStr
    full_name: str = Field(min_length=2, max_length=150)
    password: str = Field(min_length=10, max_length=128)


class LoginRequest(BaseModel):
    """Password login payload."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    """Refresh or logout token payload."""

    refresh_token: str = Field(min_length=20, max_length=512)


class TokenPairResponse(BaseModel):
    """JWT access + refresh token pair returned on login/refresh."""

    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserResponse


class UpdateProfileRequest(BaseModel):
    """Self-service profile update payload."""

    full_name: str = Field(min_length=2, max_length=150)


class AdminUserUpdateRequest(BaseModel):
    """Admin role or activation update payload."""

    role: UserRole | None = None
    is_active: bool | None = None


class PaginatedUsersResponse(BaseModel):
    """Paginated user list envelope."""

    items: list[UserResponse]
    total: int
    page: int
    page_size: int
    has_next: bool
