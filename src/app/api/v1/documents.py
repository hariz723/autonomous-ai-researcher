"""Document library upload, listing, retrieval, and deletion endpoints (/api/v1/documents)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status

from app.api.deps import (
    WorkspaceContext,
    get_document_service,
    get_workspace_context,
    require_roles,
)
from app.core.exceptions import ValidationAppError
from app.db.models.user import User
from app.schemas.document import (
    DocumentResponse,
    DocumentStatus,
    DocumentVisibility,
    PaginatedDocumentsResponse,
)
from app.services.document_service import DocumentService

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.post(
    "",
    response_model=DocumentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    request: Request,
    response: Response,
    _role_user: Annotated[User, Depends(require_roles("researcher", "reviewer", "admin"))],
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[DocumentService, Depends(get_document_service)],
    file: Annotated[UploadFile, File(...)],
    visibility: Annotated[DocumentVisibility, Form()] = "workspace",
    document_family_id: Annotated[str | None, Form()] = None,
) -> DocumentResponse:
    """Upload a PDF, TXT, MD, or DOCX document, deduplicate/version it, and enqueue RAG indexing."""
    parsed_family_id: uuid.UUID | None = None
    if document_family_id is not None and document_family_id.strip():
        try:
            parsed_family_id = uuid.UUID(document_family_id.strip())
        except ValueError as exc:
            raise ValidationAppError("document_family_id must be a valid UUID.") from exc

    raw_bytes = await file.read()
    outcome = await service.upload_document(
        workspace_id=workspace_ctx.workspace.id,
        user=workspace_ctx.user,
        filename=file.filename or "document.txt",
        raw_bytes=raw_bytes,
        content_type=file.content_type,
        visibility=visibility,
        document_family_id=parsed_family_id,
        correlation_id=getattr(request.state, "correlation_id", None),
    )
    response.status_code = (
        status.HTTP_200_OK if outcome.deduplicated else status.HTTP_202_ACCEPTED
    )
    return outcome.document


@router.get(
    "",
    response_model=PaginatedDocumentsResponse,
    status_code=status.HTTP_200_OK,
)
async def list_documents(
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[DocumentService, Depends(get_document_service)],
    doc_status: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    only_latest: bool = True,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedDocumentsResponse:
    """List workspace-accessible documents with status/search filtering and pagination."""
    return await service.list_documents(
        workspace_id=workspace_ctx.workspace.id,
        user=workspace_ctx.user,
        status=doc_status,
        search=search,
        only_latest=only_latest,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{document_id}",
    response_model=DocumentResponse,
    status_code=status.HTTP_200_OK,
)
async def get_document(
    document_id: uuid.UUID,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[DocumentService, Depends(get_document_service)],
) -> DocumentResponse:
    """Inspect metadata and ingestion status of an accessible document."""
    return await service.get_document(
        document_id=document_id,
        workspace_id=workspace_ctx.workspace.id,
        user=workspace_ctx.user,
    )


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_document(
    document_id: uuid.UUID,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[DocumentService, Depends(get_document_service)],
) -> Response:
    """Soft-delete a document and remove its Qdrant vectors and stored artifact."""
    await service.delete_document(
        document_id=document_id,
        workspace_id=workspace_ctx.workspace.id,
        user=workspace_ctx.user,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
