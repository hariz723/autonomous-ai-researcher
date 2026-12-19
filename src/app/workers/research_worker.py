"""Async research run & HITL resume worker driving AutonomousResearchFlow."""

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal, cast

import structlog
from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cache.coordination import RESEARCH_QUEUE, RedisCoordinator
from app.cache.event_bus import RunEventBus
from app.cache.redis_client import RedisManager
from app.core.config import Settings, get_settings
from app.db.repositories.quality_repo import QualityRepository
from app.db.repositories.research_repo import ResearchRepository
from app.db.session import DatabaseManager
from app.memory.qdrant_collections import KnowledgeVectorStore
from app.orchestration.llm_registry import LLMModelRegistry
from app.orchestration.persistence import PostgresFlowPersistence
from app.orchestration.research_flow import CrewAIExecutor, CrewExecutor, create_research_flow
from app.orchestration.state import ResearchFlowState
from app.services.hitl_service import HITLService
from app.services.knowledge_service import (
    EmbeddingProvider,
    KnowledgeService,
    OllamaEmbeddingClient,
)

logger = structlog.get_logger(__name__)
SessionFactory = async_sessionmaker[AsyncSession] | Callable[[], Any]


def _render_report_markdown(state: ResearchFlowState) -> str:
    report = state.draft_report
    if report is None:
        return ""
    lines = [
        f"# {report.title}",
        "",
        "## Executive Summary",
        report.executive_summary.strip(),
        "",
        "## Methodology",
        report.methodology.strip(),
        "",
    ]
    for sec in report.sections:
        lines.append(f"## {sec.title}")
        lines.append(sec.markdown_body.strip())
        if sec.citation_ids:
            lines.append("\n_Sources: " + ", ".join(f"[{c}]" for c in sec.citation_ids) + "_")
        lines.append("")
    if report.limitations:
        lines.append("## Limitations")
        lines.extend(f"- {item}" for item in report.limitations)
        lines.append("")
    if report.citations:
        lines.append("## References")
        for cit in report.citations:
            loc = f" ({cit.location})" if cit.location else ""
            lines.append(f"- **[{cit.citation_id}]** {cit.title}{loc} — `{cit.source_ref}`")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


class ResearchWorker:
    """Consumes queue:research jobs, coordinates Flow checkpoints, and commits HITL outputs."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory,
        settings: Settings,
        executor_factory: Callable[[ResearchFlowState], CrewExecutor] | None = None,
        redis_coordinator: RedisCoordinator | None = None,
        event_bus: RunEventBus | None = None,
        knowledge_store: KnowledgeVectorStore | None = None,
        embedder: EmbeddingProvider | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._executor_factory = executor_factory
        self._redis = redis_coordinator
        self._event_bus = event_bus
        self._knowledge_store = knowledge_store
        self._embedder = embedder

    def _build_default_executor(self, _state: ResearchFlowState) -> CrewExecutor:
        registry = LLMModelRegistry(self._settings)
        return CrewAIExecutor(settings=self._settings, registry=registry)

    async def process_session(
        self,
        *,
        session_id: uuid.UUID,
        workspace_id: uuid.UUID,
        persistence: PostgresFlowPersistence | None = None,
    ) -> ResearchFlowState:
        """Execute or resume a research session under a Lua-safe Redis distributed lock."""
        lock_token = uuid.uuid4().hex
        if self._redis is not None:
            acquired = await self._redis.acquire_session_lock(session_id, lock_token)
            if not acquired:
                raise RuntimeError(f"Could not acquire distributed lock for session {session_id}.")

        collected_events: list[tuple[str, dict[str, Any]]] = []
        try:
            async with self._session_factory() as db:
                res_repo = ResearchRepository(db)
                sess = await res_repo.get_session(session_id, workspace_id=workspace_id)
                if sess is None:
                    raise ValueError(f"Research session {session_id} not found.")
                req = await res_repo.get_request(sess.request_id, workspace_id=workspace_id)
                if req is None:
                    raise ValueError(f"Research request {sess.request_id} not found.")
                checkpoint = await res_repo.get_latest_checkpoint(session_id)

                if checkpoint is not None:
                    initial_state = ResearchFlowState.model_validate(checkpoint.state_payload)
                else:
                    attached_ids = await res_repo.list_attached_document_ids(req.id)
                    constraints = req.constraints_json or {}
                    raw_provider = str(constraints.get("llm_provider", "default"))
                    provider_override = (
                        raw_provider if raw_provider in ("default", "ollama", "groq") else "default"
                    )
                    initial_state = ResearchFlowState(
                        id=str(session_id),
                        workspace_id=str(workspace_id),
                        prompt=req.prompt,
                        execution_mode=cast(
                            Literal["autonomous", "supervised"], req.execution_mode
                        ),
                        research_depth=cast(
                            Literal["standard", "deep"], req.research_depth
                        ),
                        llm_provider_override=cast(
                            Literal["default", "ollama", "groq"], provider_override
                        ),
                        has_private_docs=bool(constraints.get("has_private_docs", False)),
                        attached_document_ids=[str(doc_id) for doc_id in attached_ids],
                        max_self_correction_iterations=(
                            self._settings.max_self_correction_iterations
                        ),
                        max_human_revision_iterations=self._settings.max_hitl_revisions,
                    )

                await res_repo.update_session_progress(
                    session_id,
                    workspace_id=workspace_id,
                    status="planning" if checkpoint is None else sess.status,
                    current_stage=initial_state.stage,
                    started_at=datetime.now(UTC),
                )
                await res_repo.update_request_status(
                    req.id, workspace_id=workspace_id, status="active"
                )
                await db.commit()

            flow_persistence = persistence or PostgresFlowPersistence()
            flow_persistence.save_state(
                str(session_id),
                "bootstrap",
                initial_state.model_dump(mode="json"),
            )

            executor = (
                self._executor_factory(initial_state)
                if self._executor_factory is not None
                else self._build_default_executor(initial_state)
            )
            flow = create_research_flow(
                executor=executor,
                persistence=flow_persistence,
                on_event=lambda et, payload: collected_events.append((et, payload)),
                settings=self._settings,
            )

            resume_inputs: dict[str, Any] = {"id": str(session_id)}
            if initial_state.hitl_decision in ("approved", "rejected"):
                resume_inputs["hitl_decision"] = initial_state.hitl_decision
                if initial_state.hitl_rejection_mode != "none":
                    resume_inputs["hitl_rejection_mode"] = initial_state.hitl_rejection_mode
                if initial_state.hitl_feedback:
                    resume_inputs["hitl_feedback"] = initial_state.hitl_feedback

            await flow.kickoff_async(inputs=resume_inputs)
            final_state = cast(ResearchFlowState, flow.state)

            # Persist durable checkpoints, evaluations, report versions, and events
            async with self._session_factory() as db:
                res_repo = ResearchRepository(db)
                qual_repo = QualityRepository(db)

                existing_evals = {
                    ev.iteration_number
                    for ev in await qual_repo.list_session_evaluations(session_id)
                }
                for scorecard in final_state.scorecard_history:
                    if scorecard.iteration_number not in existing_evals:
                        await qual_repo.save_evaluation(
                            session_id=session_id,
                            iteration_number=scorecard.iteration_number,
                            grounding_score=scorecard.grounding_score,
                            completeness_score=scorecard.completeness_score,
                            consistency_score=scorecard.consistency_score,
                            overall_score=scorecard.overall_score,
                            passed=scorecard.passed,
                            fact_check_summary=scorecard.fact_check_summary,
                            revision_instructions="; ".join(
                                i.actionable_feedback for i in scorecard.issues
                            )
                            or None,
                        )
                        existing_evals.add(scorecard.iteration_number)

                latest_report = await qual_repo.get_latest_session_report(
                    session_id, workspace_id=workspace_id
                )
                if final_state.draft_report is not None and (
                    latest_report is None
                    or latest_report.report_version < final_state.report_version
                ):
                    await qual_repo.create_report_version(
                        session_id=session_id,
                        workspace_id=workspace_id,
                        title=final_state.draft_report.title,
                        executive_summary=final_state.draft_report.executive_summary,
                        structured_payload=final_state.draft_report.model_dump(mode="json"),
                        markdown_content=_render_report_markdown(final_state),
                        approval_status=(
                            "approved"
                            if final_state.stage == "completed"
                            else (
                                "rejected"
                                if final_state.stage == "rejected"
                                else "pending_approval"
                            )
                        ),
                    )

                await res_repo.save_checkpoint(
                    session_id,
                    method_name=final_state.stage,
                    state_payload=final_state.model_dump(mode="json"),
                )

                if final_state.stage == "completed" and self._knowledge_store is not None:
                    knowledge_svc = KnowledgeService(
                        db_session=db,
                        vector_store=self._knowledge_store,
                        embedder=self._embedder or OllamaEmbeddingClient(self._settings),
                    )
                    hitl_svc = HITLService(
                        db_session=db,
                        settings=self._settings,
                        knowledge_service=knowledge_svc,
                    )
                    await hitl_svc.commit_approved_knowledge(
                        workspace_id=workspace_id,
                        session_id=session_id,
                        state=final_state,
                    )

                target_req_status = (
                    "completed"
                    if final_state.stage == "completed"
                    else (
                        "rejected"
                        if final_state.stage == "rejected"
                        else (
                            "awaiting_approval"
                            if final_state.stage == "awaiting_approval"
                            else "active"
                        )
                    )
                )
                await res_repo.update_session_progress(
                    session_id,
                    workspace_id=workspace_id,
                    status=final_state.stage,
                    current_stage=final_state.stage,
                    research_plan_json=(
                        final_state.plan.model_dump(mode="json") if final_state.plan else None
                    ),
                    self_correction_count=final_state.self_correction_iteration,
                    human_revision_count=final_state.human_revision_iteration,
                    completed_at=(
                        datetime.now(UTC)
                        if final_state.stage in ("completed", "rejected")
                        else None
                    ),
                    bump_version=(final_state.stage == "awaiting_approval"),
                )
                await res_repo.update_request_status(
                    req.id, workspace_id=workspace_id, status=target_req_status
                )
                for etype, epayload in collected_events:
                    await res_repo.append_run_event(
                        session_id=session_id,
                        event_type=etype,
                        payload_json=epayload,
                    )
                await db.commit()

            if self._event_bus is not None:
                for etype, epayload in collected_events:
                    await self._event_bus.emit(
                        session_id=session_id,
                        event_type=etype,
                        payload=epayload,
                        db_session=None,
                    )
            return final_state

        except Exception as exc:
            err_msg = str(exc)[:1000]
            logger.exception(
                "research_worker_session_failed",
                session_id=str(session_id),
                error=err_msg,
            )
            async with self._session_factory() as db:
                res_repo = ResearchRepository(db)
                sess = await res_repo.get_session(session_id, workspace_id=workspace_id)
                if sess is not None:
                    await res_repo.update_session_progress(
                        session_id,
                        workspace_id=workspace_id,
                        status="failed",
                        current_stage="failed",
                        error_summary=err_msg,
                        completed_at=datetime.now(UTC),
                    )
                    await res_repo.update_request_status(
                        sess.request_id, workspace_id=workspace_id, status="failed"
                    )
                    await res_repo.append_run_event(
                        session_id=session_id,
                        event_type="run_failed",
                        payload_json={"error": err_msg},
                    )
                    await db.commit()
            if self._event_bus is not None:
                await self._event_bus.emit(
                    session_id=session_id,
                    event_type="run_failed",
                    payload={"error": err_msg},
                    db_session=None,
                )
            raise
        finally:
            if self._redis is not None:
                await self._redis.release_session_lock(session_id, lock_token)

    async def run_once(self, *, timeout_seconds: int = 2) -> bool:
        """Pop and process a single job from Redis queue:research."""
        if self._redis is None:
            raise RuntimeError("RedisCoordinator is required for run_once.")
        job = await self._redis.dequeue_job(RESEARCH_QUEUE, timeout_seconds=timeout_seconds)
        if job is None:
            return False
        try:
            session_id = uuid.UUID(str(job["session_id"]))
            workspace_id = uuid.UUID(str(job["workspace_id"]))
        except (KeyError, ValueError) as exc:
            await self._redis.move_to_dlq(job, reason=f"Malformed research job: {exc}")
            return False

        try:
            await self.process_session(session_id=session_id, workspace_id=workspace_id)
            return True
        except Exception as exc:
            await self._redis.move_to_dlq(job, reason=f"Session execution failed: {exc}")
            return False


async def _main() -> None:
    settings = get_settings()
    db_mgr = DatabaseManager(settings)
    redis_mgr = RedisManager(settings)
    qdrant = AsyncQdrantClient(url=settings.qdrant_url, check_compatibility=False)
    try:
        coord = RedisCoordinator(
            redis_mgr.client,
            status_ttl_seconds=settings.redis_status_ttl_seconds,
            lock_ttl_seconds=settings.redis_lock_ttl_seconds,
        )
        worker = ResearchWorker(
            session_factory=db_mgr.session_factory,
            settings=settings,
            redis_coordinator=coord,
            event_bus=RunEventBus(redis_mgr.client),
            knowledge_store=KnowledgeVectorStore(
                qdrant, collection_name=settings.qdrant_knowledge_collection
            ),
        )
        while True:
            await worker.run_once(timeout_seconds=2)
    finally:
        await qdrant.close()
        await redis_mgr.close()
        await db_mgr.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
