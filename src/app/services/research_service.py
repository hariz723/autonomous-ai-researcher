"""Research run lifecycle, validation, timeline, SSE streaming, cancel, and retry service."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Any, Literal, cast

import redis.asyncio as aioredis
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.coordination import RESEARCH_QUEUE, RedisCoordinator
from app.cache.event_bus import RunEventBus, run_events_channel
from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models.research import ResearchRequest, ResearchSession
from app.db.models.user import User
from app.db.repositories.document_repo import DocumentRepository
from app.db.repositories.quality_repo import QualityRepository
from app.db.repositories.research_repo import ResearchRepository
from app.orchestration.llm_registry import LLMModelRegistry
from app.orchestration.state import ResearchFlowState
from app.schemas.run import (
    AgentExecutionResponse,
    ApprovalSummary,
    CitationSummary,
    CreateResearchRunRequest,
    EvaluationSummary,
    ExecutionMode,
    ExecutionTimelineResponse,
    PaginatedRunsResponse,
    ReportSummaryRef,
    ResearchDepth,
    ResearchSessionDetail,
    ResearchSessionSummary,
    RunEventResponse,
    TaskExecutionResponse,
)

_TERMINAL_SESSION_STATUSES = frozenset({"completed", "rejected", "cancelled", "failed"})
_TERMINAL_EVENT_TYPES = frozenset(
    {"run_completed", "run_rejected", "run_failed", "run_cancelled", "hitl_expired"}
)


def to_session_summary(
    session_row: ResearchSession, request_row: ResearchRequest
) -> ResearchSessionSummary:
    """Map ResearchSession + ResearchRequest ORM rows to ResearchSessionSummary DTO."""
    return ResearchSessionSummary(
        session_id=session_row.id,
        request_id=request_row.id,
        workspace_id=session_row.workspace_id,
        title=request_row.title,
        execution_mode=cast(ExecutionMode, request_row.execution_mode),
        research_depth=cast(ResearchDepth, request_row.research_depth),
        status=session_row.status,
        current_stage=session_row.current_stage,
        attempt_number=session_row.attempt_number,
        self_correction_count=session_row.self_correction_count,
        human_revision_count=session_row.human_revision_count,
        version=session_row.version,
        error_summary=session_row.error_summary,
        created_at=session_row.created_at,
        started_at=session_row.started_at,
        completed_at=session_row.completed_at,
    )


class ResearchService:
    """Coordinates workspace-scoped research requests, sessions, SSE streams, and lifecycle."""

    def __init__(
        self,
        *,
        db_session: AsyncSession,
        settings: Settings,
        redis_coordinator: RedisCoordinator | None = None,
        redis_client: aioredis.Redis | None = None,
        event_bus: RunEventBus | None = None,
    ) -> None:
        self._db = db_session
        self._settings = settings
        self._research_repo = ResearchRepository(db_session)
        self._quality_repo = QualityRepository(db_session)
        self._doc_repo = DocumentRepository(db_session)
        self._redis = redis_coordinator
        self._redis_client = redis_client
        self._event_bus = event_bus

    async def create_run(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: CreateResearchRunRequest,
        correlation_id: str | None = None,
    ) -> ResearchSessionSummary:
        """Validate document ACLs + cloud privacy policy, persist queued run, and enqueue."""
        unique_doc_ids = list(dict.fromkeys(payload.attached_document_ids))
        has_private_docs = False
        for doc_id in unique_doc_ids:
            doc = await self._doc_repo.get_document(doc_id, workspace_id=workspace_id)
            if doc is None:
                raise NotFoundError(f"Attached document {doc_id} not found in workspace.")
            if (
                doc.visibility == "private"
                and doc.uploaded_by != actor.id
                and actor.role != "admin"
            ):
                raise ForbiddenError(
                    f"Access denied to private document {doc_id}."
                )
            if doc.visibility == "private":
                has_private_docs = True

        registry = LLMModelRegistry(self._settings)
        registry.resolve_provider(
            "planner",
            requested_provider=payload.llm_provider,
            has_private_docs=has_private_docs,
        )

        constraints = {
            "allow_external_search": payload.allow_external_search,
            "allow_workspace_rag_fallback": payload.allow_workspace_rag_fallback,
            "llm_provider": payload.llm_provider,
            "has_private_docs": has_private_docs,
        }
        req_row, sess_row = await self._research_repo.create_request_and_session(
            workspace_id=workspace_id,
            user_id=actor.id,
            title=payload.title,
            prompt=payload.prompt,
            execution_mode=payload.execution_mode,
            research_depth=payload.research_depth,
            constraints_json=constraints,
            attached_document_ids=unique_doc_ids,
        )
        await self._research_repo.append_run_event(
            session_id=sess_row.id,
            event_type="run_queued",
            payload_json={
                "execution_mode": payload.execution_mode,
                "research_depth": payload.research_depth,
                "attached_documents": len(unique_doc_ids),
            },
        )
        # Commit BEFORE pushing job to Redis so worker never sees missing DB rows
        await self._db.commit()

        if self._redis is not None:
            await self._redis.enqueue_job(
                RESEARCH_QUEUE,
                {
                    "job_type": "start_run",
                    "session_id": str(sess_row.id),
                    "workspace_id": str(workspace_id),
                    "correlation_id": correlation_id,
                },
            )

        return to_session_summary(sess_row, req_row)

    async def list_runs(
        self,
        *,
        workspace_id: uuid.UUID,
        status: str | None = None,
        search: str | None = None,
        from_date: datetime | None = None,
        to_date: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginatedRunsResponse:
        pairs, total = await self._research_repo.list_sessions(
            workspace_id=workspace_id,
            status=status,
            search=search,
            from_date=from_date,
            to_date=to_date,
            page=page,
            page_size=page_size,
        )
        return PaginatedRunsResponse(
            items=[to_session_summary(sess, req) for sess, req in pairs],
            total=total,
            page=page,
            page_size=page_size,
            has_next=(page * page_size) < total,
        )

    async def get_run_detail(
        self,
        *,
        workspace_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> ResearchSessionDetail:
        sess = await self._research_repo.get_session(session_id, workspace_id=workspace_id)
        if sess is None:
            raise NotFoundError("Research session not found in workspace.")
        req = await self._research_repo.get_request(sess.request_id, workspace_id=workspace_id)
        if req is None:
            raise NotFoundError("Research request not found in workspace.")

        checkpoint = await self._research_repo.get_latest_checkpoint(session_id)
        hitl_gate = "none"
        escalation_reason: str | None = None
        if checkpoint is not None:
            flow_state = ResearchFlowState.model_validate(checkpoint.state_payload)
            hitl_gate = flow_state.hitl_gate
            escalation_reason = flow_state.escalation_reason

        eval_rows = await self._quality_repo.list_session_evaluations(session_id)
        latest_report_row = await self._quality_repo.get_latest_session_report(
            session_id, workspace_id=workspace_id
        )
        citation_rows = await self._quality_repo.list_session_citations(session_id)
        approval_rows = await self._quality_repo.list_approval_history(session_id)
        event_rows = await self._research_repo.list_run_events_after(session_id, after_seq=0)

        summary = to_session_summary(sess, req)
        return ResearchSessionDetail(
            **summary.model_dump(),
            prompt=req.prompt,
            research_plan_json=sess.research_plan_json,
            hitl_gate=hitl_gate,
            escalation_reason=escalation_reason,
            evaluations=[
                EvaluationSummary(
                    id=ev.id,
                    iteration_number=ev.iteration_number,
                    grounding_score=float(ev.grounding_score),
                    completeness_score=float(ev.completeness_score),
                    consistency_score=float(ev.consistency_score),
                    overall_score=float(ev.overall_score),
                    passed=ev.passed,
                    fact_check_summary=ev.fact_check_summary,
                    revision_instructions=ev.revision_instructions,
                    evaluated_at=ev.evaluated_at,
                )
                for ev in eval_rows
            ],
            latest_report=(
                ReportSummaryRef(
                    id=latest_report_row.id,
                    report_version=latest_report_row.report_version,
                    title=latest_report_row.title,
                    executive_summary=latest_report_row.executive_summary,
                    approval_status=latest_report_row.approval_status,
                    version=latest_report_row.version,
                    created_at=latest_report_row.created_at,
                )
                if latest_report_row is not None
                else None
            ),
            citations=[CitationSummary.model_validate(c) for c in citation_rows],
            approvals=[ApprovalSummary.model_validate(a) for a in approval_rows],
            latest_events=[RunEventResponse.model_validate(e) for e in event_rows],
        )

    async def get_timeline(
        self,
        *,
        workspace_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> ExecutionTimelineResponse:
        sess = await self._research_repo.get_session(session_id, workspace_id=workspace_id)
        if sess is None:
            raise NotFoundError("Research session not found in workspace.")
        agents, tasks, events = await self._research_repo.list_session_timeline(session_id)
        return ExecutionTimelineResponse(
            session_id=session_id,
            agent_executions=[AgentExecutionResponse.model_validate(a) for a in agents],
            task_executions=[TaskExecutionResponse.model_validate(t) for t in tasks],
            run_events=[RunEventResponse.model_validate(e) for e in events],
        )

    async def cancel_run(
        self,
        *,
        workspace_id: uuid.UUID,
        session_id: uuid.UUID,
        actor: User,
    ) -> ResearchSessionSummary:
        sess = await self._research_repo.get_session(session_id, workspace_id=workspace_id)
        if sess is None:
            raise NotFoundError("Research session not found in workspace.")
        req = await self._research_repo.get_request(sess.request_id, workspace_id=workspace_id)
        if req is None:
            raise NotFoundError("Research request not found.")
        if req.user_id != actor.id and actor.role != "admin":
            raise ForbiddenError("Only the run owner or an admin may cancel this run.")
        if sess.status in _TERMINAL_SESSION_STATUSES:
            raise ConflictError(
                f"Cannot cancel run in terminal status '{sess.status}'.",
                error_code="INVALID_STATE_TRANSITION",
            )

        updated = await self._research_repo.transition_session_optimistic(
            session_id,
            workspace_id=workspace_id,
            expected_status=sess.status,
            expected_version=sess.version,
            new_status="cancelled",
            new_stage="cancelled",
        )
        await self._research_repo.update_request_status(
            req.id, workspace_id=workspace_id, status="cancelled"
        )
        payload = {"cancelled_by": str(actor.id), "previous_status": sess.status}
        await self._research_repo.append_run_event(
            session_id=session_id,
            event_type="run_cancelled",
            payload_json=payload,
        )
        await self._db.commit()
        if self._event_bus is not None:
            await self._event_bus.emit(
                session_id=session_id,
                event_type="run_cancelled",
                payload=payload,
                db_session=None,
            )
        return to_session_summary(updated, req)

    async def retry_run(
        self,
        *,
        workspace_id: uuid.UUID,
        session_id: uuid.UUID,
        actor: User,
        correlation_id: str | None = None,
    ) -> ResearchSessionSummary:
        sess = await self._research_repo.get_session(session_id, workspace_id=workspace_id)
        if sess is None:
            raise NotFoundError("Research session not found in workspace.")
        req = await self._research_repo.get_request(sess.request_id, workspace_id=workspace_id)
        if req is None:
            raise NotFoundError("Research request not found.")
        if req.user_id != actor.id and actor.role != "admin":
            raise ForbiddenError("Only the run owner or an admin may retry this run.")

        updated = await self._research_repo.prepare_retry_session(
            session_id, workspace_id=workspace_id
        )
        await self._research_repo.update_request_status(
            req.id, workspace_id=workspace_id, status="queued"
        )
        payload = {"retried_by": str(actor.id), "attempt_number": updated.attempt_number}
        await self._research_repo.append_run_event(
            session_id=session_id,
            event_type="run_retried",
            payload_json=payload,
        )
        await self._db.commit()

        if self._redis is not None:
            await self._redis.enqueue_job(
                RESEARCH_QUEUE,
                {
                    "job_type": "resume_run",
                    "session_id": str(session_id),
                    "workspace_id": str(workspace_id),
                    "correlation_id": correlation_id,
                },
            )
        return to_session_summary(updated, req)

    async def stream_events(
        self,
        *,
        workspace_id: uuid.UUID,
        session_id: uuid.UUID,
        after_seq: int = 0,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Replay missed PG run_events and tail live Redis Pub/Sub frames with keepalives."""
        sess = await self._research_repo.get_session(session_id, workspace_id=workspace_id)
        if sess is None:
            raise NotFoundError("Research session not found in workspace.")

        last_seq = after_seq
        replayed = await self._research_repo.list_run_events_after(session_id, after_seq=after_seq)
        terminal_seen = False
        for ev in replayed:
            last_seq = max(last_seq, ev.seq)
            frame_data = {
                "seq": ev.seq,
                "session_id": str(session_id),
                "event_type": ev.event_type,
                "payload": ev.payload_json,
                "timestamp": ev.created_at.isoformat(),
            }
            yield {"id": str(ev.seq), "event": ev.event_type, "data": json.dumps(frame_data)}
            if ev.event_type in _TERMINAL_EVENT_TYPES:
                terminal_seen = True

        if terminal_seen or sess.status in _TERMINAL_SESSION_STATUSES or self._redis_client is None:
            return

        pubsub = self._redis_client.pubsub()
        channel = run_events_channel(session_id)
        await pubsub.subscribe(channel)
        loop = asyncio.get_running_loop()
        last_ping = loop.time()

        try:
            while True:
                if is_disconnected is not None and await is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg is not None and msg.get("type") == "message":
                    raw_data = msg.get("data")
                    try:
                        parsed = (
                            json.loads(raw_data)
                            if isinstance(raw_data, (str, bytes))
                            else dict(cast(dict[str, Any], raw_data))
                        )
                    except Exception:
                        continue
                    ev_seq = parsed.get("seq")
                    if isinstance(ev_seq, int):
                        if ev_seq <= last_seq:
                            continue
                        last_seq = ev_seq
                    else:
                        last_seq += 1
                        parsed["seq"] = last_seq
                    ev_type = str(parsed.get("event_type", "agent_progress"))
                    yield {
                        "id": str(last_seq),
                        "event": ev_type,
                        "data": json.dumps(parsed),
                    }
                    if ev_type in _TERMINAL_EVENT_TYPES:
                        break
                    last_ping = loop.time()
                elif (loop.time() - last_ping) >= self._settings.sse_keepalive_seconds:
                    yield {"comment": "ping"}
                    last_ping = loop.time()
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()  # type: ignore[no-untyped-call]


def parse_last_event_id(last_event_id: str | None, after_seq: int | None) -> int:
    """Resolve SSE starting sequence from query param or Last-Event-ID header."""
    if after_seq is not None and after_seq >= 0:
        return after_seq
    if last_event_id is not None and last_event_id.strip():
        try:
            parsed = int(last_event_id.strip())
            if parsed >= 0:
                return parsed
        except ValueError:
            pass
    return 0


def build_summary_from_hitl_outcome(
    *,
    session_row: ResearchSession,
    request_row: ResearchRequest,
) -> ResearchSessionSummary:
    """Convert updated session/request rows to ResearchSessionSummary."""
    return to_session_summary(session_row, request_row)


def literal_mode_or_default(value: str) -> Literal["autonomous", "supervised"]:
    return "autonomous" if value == "autonomous" else "supervised"
