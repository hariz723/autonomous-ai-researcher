"""Repository for research requests, sessions, agent/task executions, and run events."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError
from app.db.models.document import RequestDocument
from app.db.models.research import (
    AgentExecution,
    FlowCheckpoint,
    ResearchRequest,
    ResearchSession,
    RunEvent,
    TaskExecution,
)


class ResearchRepository:
    """Workspace-scoped persistence for research lifecycle and execution telemetry."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_request_and_session(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        title: str,
        prompt: str,
        execution_mode: str = "supervised",
        research_depth: str = "standard",
        constraints_json: dict[str, Any] | None = None,
        attached_document_ids: list[uuid.UUID] | None = None,
    ) -> tuple[ResearchRequest, ResearchSession]:
        request_row = ResearchRequest(
            workspace_id=workspace_id,
            user_id=user_id,
            title=title.strip(),
            prompt=prompt.strip(),
            execution_mode=execution_mode,
            research_depth=research_depth,
            constraints_json=constraints_json or {},
            status="queued",
        )
        self._session.add(request_row)
        await self._session.flush()

        for doc_id in attached_document_ids or []:
            self._session.add(RequestDocument(request_id=request_row.id, document_id=doc_id))

        session_row = ResearchSession(
            request_id=request_row.id,
            workspace_id=workspace_id,
            attempt_number=1,
            status="queued",
            current_stage="queued",
        )
        self._session.add(session_row)
        await self._session.flush()
        return request_row, session_row

    async def get_session(
        self,
        session_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
    ) -> ResearchSession | None:
        result = await self._session.execute(
            select(ResearchSession).where(
                ResearchSession.id == session_id,
                ResearchSession.workspace_id == workspace_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_request(
        self,
        request_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
    ) -> ResearchRequest | None:
        result = await self._session.execute(
            select(ResearchRequest).where(
                ResearchRequest.id == request_id,
                ResearchRequest.workspace_id == workspace_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_sessions(
        self,
        *,
        workspace_id: uuid.UUID,
        status: str | None = None,
        search: str | None = None,
        from_date: datetime | None = None,
        to_date: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[tuple[ResearchSession, ResearchRequest]], int]:
        stmt = (
            select(ResearchSession, ResearchRequest)
            .join(ResearchRequest, ResearchRequest.id == ResearchSession.request_id)
            .where(ResearchSession.workspace_id == workspace_id)
        )
        count_stmt = (
            select(func.count())
            .select_from(ResearchSession)
            .join(ResearchRequest, ResearchRequest.id == ResearchSession.request_id)
            .where(ResearchSession.workspace_id == workspace_id)
        )

        if status is not None:
            stmt = stmt.where(ResearchSession.status == status)
            count_stmt = count_stmt.where(ResearchSession.status == status)
        if search:
            pattern = f"%{search.strip()}%"
            filter_expr = or_(
                ResearchRequest.title.ilike(pattern),
                ResearchRequest.prompt.ilike(pattern),
            )
            stmt = stmt.where(filter_expr)
            count_stmt = count_stmt.where(filter_expr)
        if from_date is not None:
            stmt = stmt.where(ResearchSession.created_at >= from_date)
            count_stmt = count_stmt.where(ResearchSession.created_at >= from_date)
        if to_date is not None:
            stmt = stmt.where(ResearchSession.created_at <= to_date)
            count_stmt = count_stmt.where(ResearchSession.created_at <= to_date)

        stmt = (
            stmt.order_by(ResearchSession.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = [(row[0], row[1]) for row in (await self._session.execute(stmt)).all()]
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return rows, total

    async def transition_session_optimistic(
        self,
        session_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
        expected_status: str,
        expected_version: int,
        new_status: str,
        new_stage: str | None = None,
        increment_human_revision: bool = False,
    ) -> ResearchSession:
        """Atomically transition session state using expected_status and expected_version."""
        values: dict[str, Any] = {
            "status": new_status,
            "current_stage": new_stage or new_status,
            "version": ResearchSession.version + 1,
        }
        if increment_human_revision:
            values["human_revision_count"] = ResearchSession.human_revision_count + 1
        if new_status in ("completed", "rejected", "cancelled", "failed"):
            values["completed_at"] = datetime.now(UTC)

        result = await self._session.execute(
            update(ResearchSession)
            .where(
                ResearchSession.id == session_id,
                ResearchSession.workspace_id == workspace_id,
                ResearchSession.status == expected_status,
                ResearchSession.version == expected_version,
            )
            .values(**values)
            .returning(ResearchSession)
        )
        updated = result.scalar_one_or_none()
        if updated is None:
            raise ConflictError(
                f"Session {session_id} cannot transition from '{expected_status}' "
                f"at version {expected_version}."
            )
        return updated

    async def record_agent_execution(
        self,
        *,
        session_id: uuid.UUID,
        crew_name: str,
        agent_name: str,
        llm_model: str,
        langfuse_span_id: str | None = None,
    ) -> AgentExecution:
        row = AgentExecution(
            session_id=session_id,
            crew_name=crew_name,
            agent_name=agent_name,
            llm_model=llm_model,
            status="running",
            langfuse_span_id=langfuse_span_id,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def finish_agent_execution(
        self,
        execution: AgentExecution,
        *,
        status: str,
        iteration_count: int = 0,
        duration_ms: int | None = None,
        token_usage_json: dict[str, Any] | None = None,
    ) -> AgentExecution:
        execution.status = status
        execution.iteration_count = iteration_count
        execution.duration_ms = duration_ms
        if token_usage_json is not None:
            execution.token_usage_json = token_usage_json
        execution.finished_at = datetime.now(UTC)
        await self._session.flush()
        return execution

    async def record_task_execution(
        self,
        *,
        agent_execution_id: uuid.UUID,
        session_id: uuid.UUID,
        task_name: str,
        status: str = "running",
    ) -> TaskExecution:
        row = TaskExecution(
            agent_execution_id=agent_execution_id,
            session_id=session_id,
            task_name=task_name,
            status=status,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def finish_task_execution(
        self,
        task_row: TaskExecution,
        *,
        status: str,
        retry_count: int = 0,
        tool_calls_json: list[dict[str, Any]] | None = None,
        output_summary_json: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> TaskExecution:
        task_row.status = status
        task_row.retry_count = retry_count
        if tool_calls_json is not None:
            task_row.tool_calls_json = tool_calls_json
        if output_summary_json is not None:
            task_row.output_summary_json = output_summary_json
        task_row.error_message = error_message
        task_row.finished_at = datetime.now(UTC)
        await self._session.flush()
        return task_row

    async def append_run_event(
        self,
        *,
        session_id: uuid.UUID,
        event_type: str,
        payload_json: dict[str, Any],
    ) -> RunEvent:
        max_seq_res = await self._session.execute(
            select(func.coalesce(func.max(RunEvent.seq), 0)).where(
                RunEvent.session_id == session_id
            )
        )
        next_seq = int(max_seq_res.scalar_one()) + 1
        row = RunEvent(
            session_id=session_id,
            seq=next_seq,
            event_type=event_type,
            payload_json=payload_json,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_run_events_after(
        self,
        session_id: uuid.UUID,
        *,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[RunEvent]:
        result = await self._session.execute(
            select(RunEvent)
            .where(RunEvent.session_id == session_id, RunEvent.seq > after_seq)
            .order_by(RunEvent.seq.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def update_session_progress(
        self,
        session_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
        status: str | None = None,
        current_stage: str | None = None,
        research_plan_json: dict[str, Any] | None = None,
        self_correction_count: int | None = None,
        human_revision_count: int | None = None,
        error_summary: str | None = None,
        started_at: datetime | None = None,
        completed_at: datetime | None = None,
        bump_version: bool = False,
    ) -> ResearchSession | None:
        row = await self.get_session(session_id, workspace_id=workspace_id)
        if row is None:
            return None
        if status is not None:
            row.status = status
        if current_stage is not None:
            row.current_stage = current_stage
        if research_plan_json is not None:
            row.research_plan_json = research_plan_json
        if self_correction_count is not None:
            row.self_correction_count = self_correction_count
        if human_revision_count is not None:
            row.human_revision_count = human_revision_count
        if error_summary is not None:
            row.error_summary = error_summary
        if started_at is not None and row.started_at is None:
            row.started_at = started_at
        if completed_at is not None:
            row.completed_at = completed_at
        if bump_version:
            row.version += 1
        await self._session.flush()
        return row

    async def update_request_status(
        self,
        request_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
        status: str,
    ) -> ResearchRequest | None:
        req = await self.get_request(request_id, workspace_id=workspace_id)
        if req is None:
            return None
        req.status = status
        await self._session.flush()
        return req

    async def get_latest_checkpoint(self, session_id: uuid.UUID) -> FlowCheckpoint | None:
        result = await self._session.execute(
            select(FlowCheckpoint).where(FlowCheckpoint.session_id == session_id)
        )
        return result.scalar_one_or_none()

    async def save_checkpoint(
        self,
        session_id: uuid.UUID,
        *,
        method_name: str,
        state_payload: dict[str, Any],
        schema_version: int = 1,
    ) -> FlowCheckpoint:
        existing = await self.get_latest_checkpoint(session_id)
        if existing is None:
            existing = FlowCheckpoint(
                session_id=session_id,
                method_name=method_name,
                schema_version=schema_version,
                state_payload=state_payload,
            )
            self._session.add(existing)
        else:
            existing.method_name = method_name
            existing.schema_version = schema_version
            existing.state_payload = state_payload
        await self._session.flush()
        return existing

    async def list_stale_awaiting_approval_sessions(
        self,
        *,
        updated_before: datetime,
        limit: int = 100,
    ) -> list[ResearchSession]:
        result = await self._session.execute(
            select(ResearchSession)
            .where(
                ResearchSession.status == "awaiting_approval",
                ResearchSession.updated_at <= updated_before,
            )
            .order_by(ResearchSession.updated_at.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_attached_document_ids(self, request_id: uuid.UUID) -> list[uuid.UUID]:
        result = await self._session.execute(
            select(RequestDocument.document_id).where(RequestDocument.request_id == request_id)
        )
        return list(result.scalars().all())

    async def list_session_timeline(
        self, session_id: uuid.UUID
    ) -> tuple[list[AgentExecution], list[TaskExecution], list[RunEvent]]:
        agents_res = await self._session.execute(
            select(AgentExecution)
            .where(AgentExecution.session_id == session_id)
            .order_by(AgentExecution.started_at.asc())
        )
        tasks_res = await self._session.execute(
            select(TaskExecution)
            .where(TaskExecution.session_id == session_id)
            .order_by(TaskExecution.started_at.asc())
        )
        events_res = await self._session.execute(
            select(RunEvent)
            .where(RunEvent.session_id == session_id)
            .order_by(RunEvent.seq.asc())
        )
        return (
            list(agents_res.scalars().all()),
            list(tasks_res.scalars().all()),
            list(events_res.scalars().all()),
        )

    async def prepare_retry_session(
        self,
        session_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
    ) -> ResearchSession:
        """Atomically transition a failed session back to queued for checkpoint retry."""
        result = await self._session.execute(
            update(ResearchSession)
            .where(
                ResearchSession.id == session_id,
                ResearchSession.workspace_id == workspace_id,
                ResearchSession.status == "failed",
            )
            .values(
                status="queued",
                current_stage="queued",
                error_summary=None,
                completed_at=None,
                attempt_number=ResearchSession.attempt_number + 1,
                version=ResearchSession.version + 1,
            )
            .returning(ResearchSession)
        )
        updated = result.scalar_one_or_none()
        if updated is None:
            raise ConflictError(
                f"Session {session_id} can only be retried when status is 'failed'."
            )
        return updated
