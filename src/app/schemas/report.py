"""Pydantic v2 DTOs for structured research reports and export formats."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.run import CitationSummary

ReportExportFormat = Literal["markdown", "json", "pdf", "docx"]


class ResearchReportResponse(BaseModel):
    """Full structured + Markdown research report with citations and approval metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: uuid.UUID
    workspace_id: uuid.UUID
    report_version: int
    title: str
    executive_summary: str
    structured_payload: dict[str, Any]
    markdown_content: str
    citations: list[CitationSummary] = Field(default_factory=list)
    approval_status: str
    version: int
    created_at: datetime
    updated_at: datetime
