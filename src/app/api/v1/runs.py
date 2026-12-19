"""Research run creation, listing, detail, SSE streaming, timeline, HITL, cancel & retry."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, status
from sse_starlette.sse import EventSourceResponse

from app.api.deps import (
    WorkspaceContext,
    get_hitl_service,
    get_research_service,
    get_workspace_context,
    require_roles,
)
from app.db.models.user import User
from app.db.repositories.research_repo import ResearchRepository
from app.schemas.run import (
    CreateResearchRunRequest,
    ExecutionTimelineResponse,
    HITLDecisionRequest,
    PaginatedRunsResponse,
    ResearchSessionDetail,
    ResearchSessionSummary,
)
from app.services.hitl_service import HITLDecisionInput, HITLService
from app.services.research_service import (
    ResearchService,
    parse_last_event_id,
    to_session_summary,
)

router = APIRouter(prefix="/runs", tags=["Research Runs & HITL"])


@router.post(
    "",
    response_model=ResearchSessionSummary,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_run(
    request: Request,
    payload: CreateResearchRunRequest,
    _role_user: Annotated[User, Depends(require_roles("researcher", "reviewer", "admin"))],
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[ResearchService, Depends(get_research_service)],
) -> ResearchSessionSummary:
    """Create a research request + queued session and enqueue to Redis worker."""
    return await service.create_run(
        workspace_id=workspace_ctx.workspace.id,
        actor=workspace_ctx.user,
        payload=payload,
        correlation_id=getattr(request.state, "correlation_id", None),
    )


@router.get(
    "",
    response_model=PaginatedRunsResponse,
    status_code=status.HTTP_200_OK,
)
async def list_runs(
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[ResearchService, Depends(get_research_service)],
    run_status: Annotated[str | None, Query(alias="status", max_length=32)] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedRunsResponse:
    """List research runs in the active workspace."""
    return await service.list_runs(
        workspace_id=workspace_ctx.workspace.id,
        status=run_status,
        search=search,
        from_date=from_date,
        to_date=to_date,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{session_id}",
    response_model=ResearchSessionDetail,
    status_code=status.HTTP_200_OK,
)
async def get_run_detail(
    session_id: uuid.UUID,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[ResearchService, Depends(get_research_service)],
) -> ResearchSessionDetail:
    """Get full session snapshot including plan, evaluations, citations, report, and events."""
    return await service.get_run_detail(
        workspace_id=workspace_ctx.workspace.id,
        session_id=session_id,
    )


@router.get("/{session_id}/events")
async def stream_run_events(
    session_id: uuid.UUID,
    request: Request,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[ResearchService, Depends(get_research_service)],
    after_seq: Annotated[int | None, Query(ge=0)] = None,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> EventSourceResponse:
    """Stream real-time RunEvent SSE frames with PostgreSQL replay and Redis Pub/Sub."""
    start_seq = parse_last_event_id(last_event_id, after_seq)
    generator = service.stream_events(
        workspace_id=workspace_ctx.workspace.id,
        session_id=session_id,
        after_seq=start_seq,
        is_disconnected=request.is_disconnected,
    )
    return EventSourceResponse(generator)


@router.get(
    "/{session_id}/timeline",
    response_model=ExecutionTimelineResponse,
    status_code=status.HTTP_200_OK,
)
async def get_run_timeline(
    session_id: uuid.UUID,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[ResearchService, Depends(get_research_service)],
) -> ExecutionTimelineResponse:
    """Return ordered agent executions, task executions, and lifecycle events."""
    return await service.get_timeline(
        workspace_id=workspace_ctx.workspace.id,
        session_id=session_id,
    )


@router.post(
    "/{session_id}/decision",
    response_model=ResearchSessionSummary,
    status_code=status.HTTP_200_OK,
)
async def submit_hitl_decision(
    session_id: uuid.UUID,
    request: Request,
    payload: HITLDecisionRequest,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    hitl_service: Annotated[HITLService, Depends(get_hitl_service)],
) -> ResearchSessionSummary:
    """Submit an optimistic-locked HITL plan/report approval or rejection decision."""
    outcome = await hitl_service.submit_decision(
        workspace_id=workspace_ctx.workspace.id,
        session_id=session_id,
        actor=workspace_ctx.user,
        payload=HITLDecisionInput(
            gate_type=payload.gate_type,
            decision=payload.decision,
            rejection_mode=payload.rejection_mode,
            feedback=payload.feedback,
            edited_plan=payload.edited_plan,
            target_section_id=payload.target_section_id,
            expected_version=payload.expected_version,
        ),
        correlation_id=getattr(request.state, "correlation_id", None),
    )
    repo = ResearchRepository(hitl_service._db)
    sess = await repo.get_session(outcome.session_id, workspace_id=workspace_ctx.workspace.id)
    assert sess is not None
    req = await repo.get_request(sess.request_id, workspace_id=workspace_ctx.workspace.id)
    assert req is not None
    return to_session_summary(sess, req)


@router.post(
    "/{session_id}/cancel",
    response_model=ResearchSessionSummary,
    status_code=status.HTTP_200_OK,
)
async def cancel_run(
    session_id: uuid.UUID,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[ResearchService, Depends(get_research_service)],
) -> ResearchSessionSummary:
    """Cancel an active or awaiting_approval research session (owner or admin)."""
    return await service.cancel_run(
        workspace_id=workspace_ctx.workspace.id,
        session_id=session_id,
        actor=workspace_ctx.user,
    )


@router.post(
    "/{session_id}/retry",
    response_model=ResearchSessionSummary,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_run(
    session_id: uuid.UUID,
    request: Request,
    workspace_ctx: Annotated[WorkspaceContext, Depends(get_workspace_context)],
    service: Annotated[ResearchService, Depends(get_research_service)],
) -> ResearchSessionSummary:
    """Resume a failed research session from its last valid checkpoint (owner or admin)."""
    return await service.retry_run(
        workspace_id=workspace_ctx.workspace.id,
        session_id=session_id,
        actor=workspace_ctx.user,
        correlation_id=getattr(request.state, "correlation_id", None),
    )
