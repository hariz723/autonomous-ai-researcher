"""Pydantic v2 schemas for document upload, listing, versioning, and status."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

DocumentVisibility = Literal["workspace", "private"]
DocumentStatus = Literal["uploaded", "processing", "indexed", "failed"]


class DocumentResponse(BaseModel):
    """Public document metadata returned by /api/v1/documents endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    uploaded_by: uuid.UUID
    document_family_id: uuid.UUID
    version_number: int
    is_latest: bool
    visibility: DocumentVisibility
    filename: str
    mime_type: str
    sha256_hash: str
    file_size_bytes: int
    status: DocumentStatus
    chunk_count: int
    error_message: str | None = None
    deduplicated: bool = False
    created_at: datetime
    updated_at: datetime


class PaginatedDocumentsResponse(BaseModel):
    """Paginated list envelope for workspace documents."""

    items: list[DocumentResponse]
    total: int
    page: int
    page_size: int
    has_next: bool
