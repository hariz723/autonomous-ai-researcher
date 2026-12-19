"""Report retrieval and multi-format download endpoints (/api/v1/reports)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import (
    WorkspaceContext,
    get_report_export_service,
    get_settings_service,
    get_workspace_context,
)
from app.schemas.report import ReportExportFormat, ResearchReportResponse
from app.services.report_export_service import ReportExportService
from app.services.settings_service import SettingsService

router = APIRouter(prefix="/reports", tags=["Reports"])


@router.get(
    "/{report_id}",
    response_model=ResearchReportResponse,
    status_code=status.HTTP_200_OK,
)
async def get_report(
    report_id: uuid.UUID,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[ReportExportService, Depends(get_report_export_service)],
) -> ResearchReportResponse:
    """Return structured JSON, Markdown, citations, and approval status for a report."""
    return await service.get_report(
        report_id=report_id,
        workspace_id=workspace_ctx.workspace.id,
    )


@router.get("/{report_id}/download", status_code=status.HTTP_200_OK)
async def download_report(
    report_id: uuid.UUID,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[ReportExportService, Depends(get_report_export_service)],
    settings_service: Annotated[SettingsService, Depends(get_settings_service)],
    export_format: Annotated[ReportExportFormat, Query(alias="format")] = "markdown",
) -> Response:
    """Export an approved (or draft-watermarked if allowed) report as MD, JSON, PDF, or DOCX."""
    overrides = await settings_service.load_overrides()
    req_approval = overrides.get("require_approval_for_export")
    exported = await service.export_report(
        report_id=report_id,
        workspace_id=workspace_ctx.workspace.id,
        fmt=export_format,
        require_approval_for_export=bool(req_approval) if req_approval is not None else None,
    )
    return Response(
        content=exported.content,
        media_type=exported.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{exported.filename}"',
        },
    )
