"""Pydantic v2 DTOs for workspace Long-Term Knowledge Explorer CRUD."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

KnowledgeStatus = Literal["active", "superseded", "archived"]


class KnowledgeEntryResponse(BaseModel):
    """Verified institutional knowledge entry persisted in PostgreSQL & Qdrant."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    source_session_id: uuid.UUID | None = None
    topic: str
    claim_text: str
    confidence_score: float
    status: KnowledgeStatus
    qdrant_point_id: uuid.UUID
    provenance_json: dict[str, Any]
    verified_at: datetime


class PaginatedKnowledgeResponse(BaseModel):
    """Paginated list envelope for workspace knowledge entries."""

    items: list[KnowledgeEntryResponse]
    total: int
    page: int
    page_size: int
    has_next: bool


class UpdateKnowledgeRequest(BaseModel):
    """Reviewer/Admin payload to edit claim text, topic, or status."""

    claim_text: str | None = Field(default=None, min_length=5, max_length=4000)
    topic: str | None = Field(default=None, min_length=2, max_length=255)
    status: KnowledgeStatus | None = None
