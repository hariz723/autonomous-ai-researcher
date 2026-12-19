"""HITL approval/rejection governance, optimistic locking, knowledge gate, and watchdog."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.coordination import RESEARCH_QUEUE, RedisCoordinator
from app.cache.event_bus import RunEventBus
from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationAppError,
)
from app.db.models.user import User
from app.db.repositories.quality_repo import QualityRepository
from app.db.repositories.research_repo import ResearchRepository
from app.orchestration.revision import build_human_feedback_issues
from app.orchestration.schemas import ResearchPlan
from app.orchestration.state import ResearchFlowState
from app.services.knowledge_service import KnowledgeCommitResult, KnowledgeService


class HITLDecisionInput(BaseModel):
    """Typed HITL plan/report decision payload matching api-contracts.md Section 2.4."""

    gate_type: Literal["plan_approval", "report_approval"]
    decision: Literal["approved", "rejected"]
    rejection_mode: Literal["request_revision", "terminal_reject"] | None = None
    feedback: str | None = Field(default=None, max_length=4000)
    edited_plan: ResearchPlan | None = None
    target_section_id: str | None = Field(default=None, max_length=128)
    expected_version: int = Field(ge=1)


@dataclass(frozen=True)
class HITLDecisionOutcome:
    """Result returned after committing an atomic HITL decision."""

    session_id: uuid.UUID
    status: str
    current_stage: str
    version: int
    human_revision_count: int
    gate_type: str
    decision: str
    report_approval_status: str | None
    enqueued_resume: bool


@dataclass(frozen=True)
class WatchdogSweepResult:
    """Summary of HITL timeout reminders and auto-expirations."""

    reminders_sent: int
    expired_sessions: int
    reminded_session_ids: list[uuid.UUID]
    expired_session_ids: list[uuid.UUID]


class HITLService:
    """Enforces RBAC, optimistic locking, immutable audit history, and knowledge commit gates."""

    def __init__(
        self,
        *,
        db_session: AsyncSession,
        settings: Settings,
        redis_coordinator: RedisCoordinator | None = None,
        event_bus: RunEventBus | None = None,
        knowledge_service: KnowledgeService | None = None,
    ) -> None:
        self._db = db_session
        self._settings = settings
        self._research_repo = ResearchRepository(db_session)
        self._quality_repo = QualityRepository(db_session)
        self._redis = redis_coordinator
        self._event_bus = event_bus
        self._knowledge = knowledge_service

    def _authorize_actor(self, *, actor: User, request_owner_id: uuid.UUID) -> None:
        if actor.role in ("reviewer", "admin"):
            return
        if actor.id == request_owner_id and self._settings.allow_self_approval:
            return
        raise ForbiddenError(
            "Only a reviewer, admin, or authorized owner (when ALLOW_SELF_APPROVAL=true) "
            "may decide an HITL gate."
        )

    async def submit_decision(
        self,
        *,
        workspace_id: uuid.UUID,
        session_id: uuid.UUID,
        actor: User,
        payload: HITLDecisionInput,
        correlation_id: str | None = None,
    ) -> HITLDecisionOutcome:
        """Atomically record an HITL decision with optimistic locking and enqueue resume."""
        session_row = await self._research_repo.get_session(session_id, workspace_id=workspace_id)
        if session_row is None:
            raise NotFoundError("Research session not found in workspace.")

        request_row = await self._research_repo.get_request(
            session_row.request_id, workspace_id=workspace_id
        )
        if request_row is None:
            raise NotFoundError("Parent research request not found.")

        self._authorize_actor(actor=actor, request_owner_id=request_row.user_id)

        if session_row.status != "awaiting_approval":
            raise ConflictError(
                f"Session is no longer awaiting_approval (current status: {session_row.status}).",
                error_code="HITL_INVALID_STATE",
            )
        if session_row.version != payload.expected_version:
            raise ConflictError(
                f"Session version conflict (expected {payload.expected_version}, "
                f"actual {session_row.version}).",
                error_code="HITL_VERSION_CONFLICT",
            )

        checkpoint = await self._research_repo.get_latest_checkpoint(session_id)
        flow_state = (
            ResearchFlowState.model_validate(checkpoint.state_payload)
            if checkpoint is not None
            else ResearchFlowState(
                id=str(session_id),
                workspace_id=str(workspace_id),
                prompt=request_row.prompt,
                hitl_gate=payload.gate_type,
            )
        )
        if flow_state.hitl_gate not in ("none", payload.gate_type):
            raise ConflictError(
                f"Session is awaiting '{flow_state.hitl_gate}', not '{payload.gate_type}'.",
                error_code="HITL_GATE_MISMATCH",
            )

        if payload.decision == "rejected":
            if not payload.feedback or not payload.feedback.strip():
                raise ValidationAppError("feedback is mandatory when rejecting an HITL gate.")
            if payload.rejection_mode is None:
                raise ValidationAppError(
                    "rejection_mode ('request_revision' or 'terminal_reject') is required."
                )
            if (
                payload.rejection_mode == "request_revision"
                and session_row.human_revision_count >= self._settings.max_hitl_revisions
            ):
                raise ConflictError(
                    f"Maximum HITL revisions ({self._settings.max_hitl_revisions}) reached; "
                    "only terminal_reject or approved is permitted.",
                    error_code="HITL_MAX_REVISIONS_REACHED",
                )

        latest_report = (
            await self._quality_repo.get_latest_session_report(
                session_id, workspace_id=workspace_id
            )
            if payload.gate_type == "report_approval"
            else None
        )

        enqueued_resume = False
        report_status: str | None = latest_report.approval_status if latest_report else None
        event_type = "hitl_approved" if payload.decision == "approved" else "hitl_rejected"

        if payload.decision == "approved":
            if payload.gate_type == "plan_approval":
                new_status = "researching"
                flow_state.hitl_gate = "plan_approval"
                flow_state.hitl_decision = "approved"
                flow_state.hitl_feedback = payload.feedback
                if payload.edited_plan is not None:
                    flow_state.plan = payload.edited_plan
                    session_row.research_plan_json = payload.edited_plan.model_dump(mode="json")
            else:
                new_status = "finalizing"
                flow_state.hitl_gate = "report_approval"
                flow_state.hitl_decision = "approved"
                flow_state.hitl_feedback = payload.feedback
                if latest_report is not None:
                    updated_rep = await self._quality_repo.update_report_approval_optimistic(
                        latest_report.id,
                        workspace_id=workspace_id,
                        expected_version=latest_report.version,
                        approval_status="approved",
                    )
                    report_status = updated_rep.approval_status

            updated_session = await self._research_repo.transition_session_optimistic(
                session_id,
                workspace_id=workspace_id,
                expected_status="awaiting_approval",
                expected_version=payload.expected_version,
                new_status=new_status,
                new_stage=new_status,
            )
            enqueued_resume = True
        else:
            rejection_mode = payload.rejection_mode or "terminal_reject"
            if rejection_mode == "request_revision":
                new_status = (
                    "planning" if payload.gate_type == "plan_approval" else "self_correcting"
                )
                updated_session = await self._research_repo.transition_session_optimistic(
                    session_id,
                    workspace_id=workspace_id,
                    expected_status="awaiting_approval",
                    expected_version=payload.expected_version,
                    new_status=new_status,
                    new_stage=new_status,
                    increment_human_revision=True,
                )
                flow_state.hitl_gate = payload.gate_type
                flow_state.hitl_decision = "rejected"
                flow_state.hitl_rejection_mode = "request_revision"
                flow_state.hitl_feedback = payload.feedback
                if payload.gate_type == "report_approval":
                    flow_state.active_revision_issues = build_human_feedback_issues(
                        feedback=payload.feedback or "",
                        report=flow_state.draft_report,
                        target_section_id=payload.target_section_id,
                    )
                enqueued_resume = True
            else:
                updated_session = await self._research_repo.transition_session_optimistic(
                    session_id,
                    workspace_id=workspace_id,
                    expected_status="awaiting_approval",
                    expected_version=payload.expected_version,
                    new_status="rejected",
                    new_stage="rejected",
                )
                await self._research_repo.update_request_status(
                    request_row.id, workspace_id=workspace_id, status="rejected"
                )
                if latest_report is not None:
                    updated_rep = await self._quality_repo.update_report_approval_optimistic(
                        latest_report.id,
                        workspace_id=workspace_id,
                        expected_version=latest_report.version,
                        approval_status="rejected",
                    )
                    report_status = updated_rep.approval_status
                flow_state.hitl_gate = payload.gate_type
                flow_state.hitl_decision = "rejected"
                flow_state.hitl_rejection_mode = "terminal_reject"
                flow_state.hitl_feedback = payload.feedback
                flow_state.stage = "rejected"
                event_type = "run_rejected"

        approval_row = await self._quality_repo.record_approval_decision(
            session_id=session_id,
            reviewer_id=actor.id,
            gate_type=payload.gate_type,
            decision=payload.decision,
            report_id=latest_report.id if latest_report else None,
            feedback=payload.feedback,
        )

        await self._research_repo.save_checkpoint(
            session_id,
            method_name="hitl_decision",
            state_payload=flow_state.model_dump(mode="json"),
        )

        event_payload: dict[str, Any] = {
            "gate_type": payload.gate_type,
            "decision": payload.decision,
            "rejection_mode": payload.rejection_mode,
            "reviewer_id": str(actor.id),
            "version": updated_session.version,
        }
        await self._research_repo.append_run_event(
            session_id=session_id,
            event_type=event_type,
            payload_json=event_payload,
        )

        # Commit Postgres state BEFORE pushing resume job to Redis
        await self._db.commit()

        if self._event_bus is not None:
            await self._event_bus.emit(
                session_id=session_id,
                event_type=event_type,
                payload=event_payload,
                db_session=None,
            )

        if enqueued_resume and self._redis is not None:
            await self._redis.enqueue_job(
                RESEARCH_QUEUE,
                {
                    "job_type": "resume_run",
                    "session_id": str(session_id),
                    "workspace_id": str(workspace_id),
                    "gate_type": payload.gate_type,
                    "correlation_id": correlation_id,
                },
            )

        return HITLDecisionOutcome(
            session_id=session_id,
            status=updated_session.status,
            current_stage=updated_session.current_stage,
            version=updated_session.version,
            human_revision_count=updated_session.human_revision_count,
            gate_type=payload.gate_type,
            decision=approval_row.decision,
            report_approval_status=report_status,
            enqueued_resume=enqueued_resume,
        )

    async def commit_approved_knowledge(
        self,
        *,
        workspace_id: uuid.UUID,
        session_id: uuid.UUID,
        state: ResearchFlowState,
    ) -> KnowledgeCommitResult:
        """Commit candidate claims ONLY after report HITL approval is persisted."""
        if self._knowledge is None:
            return KnowledgeCommitResult(committed_count=0, entry_ids=[])

        session_row = await self._research_repo.get_session(session_id, workspace_id=workspace_id)
        if session_row is None:
            raise NotFoundError("Research session not found in workspace.")
        if session_row.status not in ("finalizing", "completed"):
            raise ConflictError(
                "Long-term knowledge commit blocked until HITL report approval.",
                error_code="KNOWLEDGE_COMMIT_BLOCKED",
            )

        latest_report = await self._quality_repo.get_latest_session_report(
            session_id, workspace_id=workspace_id
        )
        if latest_report is None or latest_report.approval_status != "approved":
            raise ConflictError(
                "Report must have approval_status='approved' before committing knowledge.",
                error_code="KNOWLEDGE_COMMIT_BLOCKED",
            )

        claims = state.draft_report.candidate_claims if state.draft_report else []
        if not claims:
            return KnowledgeCommitResult(committed_count=0, entry_ids=[])

        return await self._knowledge.commit_verified_claims(
            workspace_id=workspace_id,
            session_id=session_id,
            claims=claims,
        )


class HITLWatchdog:
    """Periodic watchdog emitting 50% approval reminders and optional auto-expiry."""

    def __init__(
        self,
        *,
        db_session: AsyncSession,
        settings: Settings,
        event_bus: RunEventBus | None = None,
    ) -> None:
        self._db = db_session
        self._settings = settings
        self._repo = ResearchRepository(db_session)
        self._event_bus = event_bus

    async def sweep_timeouts(self, *, now: datetime | None = None) -> WatchdogSweepResult:
        """Check awaiting_approval sessions for 50% reminder and 100% expiry windows."""
        current = now or datetime.now(UTC)
        timeout_hours = float(self._settings.hitl_approval_timeout_hours)
        reminder_cutoff = current - timedelta(hours=timeout_hours * 0.5)
        expire_cutoff = current - timedelta(hours=timeout_hours)

        stale_sessions = await self._repo.list_stale_awaiting_approval_sessions(
            updated_before=reminder_cutoff
        )
        reminded_ids: list[uuid.UUID] = []
        expired_ids: list[uuid.UUID] = []
        pending_events: list[tuple[uuid.UUID, str, dict[str, Any]]] = []

        for sess in stale_sessions:
            updated_at = (
                sess.updated_at.replace(tzinfo=UTC)
                if sess.updated_at.tzinfo is None
                else sess.updated_at
            )
            checkpoint = await self._repo.get_latest_checkpoint(sess.id)
            flow_state = (
                ResearchFlowState.model_validate(checkpoint.state_payload)
                if checkpoint is not None
                else None
            )

            if updated_at <= expire_cutoff and self._settings.hitl_auto_expire:
                await self._repo.transition_session_optimistic(
                    sess.id,
                    workspace_id=sess.workspace_id,
                    expected_status="awaiting_approval",
                    expected_version=sess.version,
                    new_status="cancelled",
                    new_stage="expired",
                )
                await self._repo.update_request_status(
                    sess.request_id, workspace_id=sess.workspace_id, status="cancelled"
                )
                payload = {
                    "reason": "hitl_approval_timeout",
                    "timeout_hours": self._settings.hitl_approval_timeout_hours,
                }
                await self._repo.append_run_event(
                    session_id=sess.id,
                    event_type="hitl_expired",
                    payload_json=payload,
                )
                pending_events.append((sess.id, "hitl_expired", payload))
                expired_ids.append(sess.id)
            elif flow_state is None or not flow_state.hitl_reminder_sent:
                if flow_state is not None:
                    flow_state.hitl_reminder_sent = True
                    await self._repo.save_checkpoint(
                        sess.id,
                        method_name="hitl_reminder",
                        state_payload=flow_state.model_dump(mode="json"),
                    )
                payload = {
                    "timeout_hours": self._settings.hitl_approval_timeout_hours,
                    "gate": flow_state.hitl_gate if flow_state else "unknown",
                }
                await self._repo.append_run_event(
                    session_id=sess.id,
                    event_type="hitl_reminder",
                    payload_json=payload,
                )
                pending_events.append((sess.id, "hitl_reminder", payload))
                reminded_ids.append(sess.id)

        if reminded_ids or expired_ids:
            await self._db.commit()

        if self._event_bus is not None:
            for sid, etype, epayload in pending_events:
                await self._event_bus.emit(
                    session_id=sid,
                    event_type=etype,
                    payload=epayload,
                    db_session=None,
                )

        return WatchdogSweepResult(
            reminders_sent=len(reminded_ids),
            expired_sessions=len(expired_ids),
            reminded_session_ids=reminded_ids,
            expired_session_ids=expired_ids,
        )
