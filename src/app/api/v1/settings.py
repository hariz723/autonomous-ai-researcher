"""Runtime configuration & admin threshold override endpoints (/api/v1/settings)."""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import get_current_user, get_settings_service, require_roles
from app.db.models.user import User
from app.schemas.settings import RuntimeConfigSummary, ThresholdOverrideRequest
from app.services.settings_service import SettingsService

router = APIRouter(prefix="/settings", tags=["Settings"])


@router.get(
    "/runtime",
    response_model=RuntimeConfigSummary,
    status_code=status.HTTP_200_OK,
)
async def get_runtime_settings(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SettingsService, Depends(get_settings_service)],
) -> RuntimeConfigSummary:
    """Return non-secret runtime model, loop, and quality configuration."""
    return await service.get_runtime_summary(actor=current_user)


@router.patch(
    "/thresholds",
    response_model=RuntimeConfigSummary,
    status_code=status.HTTP_200_OK,
)
async def update_runtime_thresholds(
    payload: ThresholdOverrideRequest,
    admin_user: Annotated[User, Depends(require_roles("admin"))],
    service: Annotated[SettingsService, Depends(get_settings_service)],
) -> RuntimeConfigSummary:
    """Update bounded self-correction, HITL, and evaluation thresholds (admin only)."""
    return await service.update_thresholds(actor=admin_user, payload=payload)
