"""Master CrewAI Flow coordinating all 4 Crews, self-correction bounds, and HITL gates."""

from collections.abc import Callable
from typing import Any, Protocol, cast

import structlog
from crewai.crews.crew_output import CrewOutput
from crewai.flow.flow import Flow, listen, or_, router, start
from crewai.flow.persistence import FlowPersistence, persist
from pydantic import BaseModel

from app.core.config import Settings
from app.orchestration.agents import AgentSuite, build_agent_suite
from app.orchestration.crews import (
    build_analysis_crew,
    build_knowledge_crew,
    build_planning_crew,
    build_qa_crew,
    build_research_crew,
)
from app.orchestration.llm_registry import LLMModelRegistry
from app.orchestration.persistence import PostgresFlowPersistence
from app.orchestration.schemas import (
    AnalysisSynthesis,
    ConsolidatedEvidenceBundle,
    EvaluationScorecard,
    FactCheckReport,
    KnowledgeReconciliationResult,
    ResearchPlan,
    StructuredResearchReport,
)
from app.orchestration.state import ResearchFlowState
from app.orchestration.tool_interfaces import AgentToolset

logger = structlog.get_logger(__name__)


def _extract_pydantic[ModelT: BaseModel](
    result: Any, expected_type: type[ModelT], crew_name: str
) -> ModelT:
    if isinstance(result, CrewOutput) and isinstance(result.pydantic, expected_type):
        return result.pydantic
    raise ValueError(f"{crew_name} did not return a valid {expected_type.__name__}.")


class CrewExecutor(Protocol):
    """Protocol abstracting Crew execution for clean production and mocked Flow tests."""

    async def run_planning(self, state: ResearchFlowState) -> ResearchPlan: ...

    async def run_research(self, state: ResearchFlowState) -> ConsolidatedEvidenceBundle: ...

    async def run_analysis(self, state: ResearchFlowState) -> AnalysisSynthesis: ...

    async def run_knowledge(
        self, state: ResearchFlowState
    ) -> tuple[KnowledgeReconciliationResult | None, StructuredResearchReport]: ...

    async def run_qa(
        self, state: ResearchFlowState
    ) -> tuple[FactCheckReport | None, EvaluationScorecard]: ...


class CrewAIExecutor:
    """Default CrewExecutor running real CrewAI Crews via akickoff()."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: LLMModelRegistry,
        toolset: AgentToolset | None = None,
        step_callback: Any = None,
        task_callback: Any = None,
        verbose: bool = False,
    ) -> None:
        self._settings = settings
        self._registry = registry
        self._toolset = toolset or AgentToolset()
        self._step_callback = step_callback
        self._task_callback = task_callback
        self._verbose = verbose

    def _agents(self, state: ResearchFlowState) -> AgentSuite:
        return build_agent_suite(
            registry=self._registry,
            toolset=self._toolset,
            requested_provider=state.llm_provider_override,
            has_private_docs=state.has_private_docs,
            hierarchical_research=(state.research_depth == "deep"),
            verbose=self._verbose,
        )

    def _max_rpm(self, state: ResearchFlowState) -> int:
        return self._registry.effective_max_rpm(
            requested_provider=state.llm_provider_override,
            has_private_docs=state.has_private_docs,
        )

    async def run_planning(self, state: ResearchFlowState) -> ResearchPlan:
        agents = self._agents(state)
        crew = build_planning_crew(
            agents,
            max_rpm=self._max_rpm(state),
            step_callback=self._step_callback,
            task_callback=self._task_callback,
            verbose=self._verbose,
        )
        result = await crew.akickoff(
            inputs={
                "prompt": state.prompt,
                "attached_document_ids": ", ".join(state.attached_document_ids) or "none",
                "revision_instructions": state.hitl_feedback or "none",
            }
        )
        return _extract_pydantic(result, ResearchPlan, "Planning Crew")

    async def run_research(self, state: ResearchFlowState) -> ConsolidatedEvidenceBundle:
        agents = self._agents(state)
        crew = build_research_crew(
            agents,
            depth=state.research_depth,
            max_rpm=self._max_rpm(state),
            step_callback=self._step_callback,
            task_callback=self._task_callback,
            verbose=self._verbose,
        )
        revision_hint = (
            "; ".join(i.actionable_feedback for i in state.evaluation.issues)
            if state.evaluation and state.evaluation.issues
            else (state.hitl_feedback or "none")
        )
        result = await crew.akickoff(
            inputs={
                "plan_json": state.plan.model_dump_json() if state.plan else "{}",
                "attached_document_ids": ", ".join(state.attached_document_ids) or "none",
                "revision_instructions": revision_hint,
            }
        )
        return _extract_pydantic(result, ConsolidatedEvidenceBundle, "Research Crew")

    async def run_analysis(self, state: ResearchFlowState) -> AnalysisSynthesis:
        agents = self._agents(state)
        crew = build_analysis_crew(
            agents,
            max_rpm=self._max_rpm(state),
            step_callback=self._step_callback,
            task_callback=self._task_callback,
            verbose=self._verbose,
        )
        result = await crew.akickoff(
            inputs={
                "evidence_json": (
                    state.evidence_bundle.model_dump_json() if state.evidence_bundle else "{}"
                )
            }
        )
        return _extract_pydantic(result, AnalysisSynthesis, "Analysis Crew")

    async def run_knowledge(
        self, state: ResearchFlowState
    ) -> tuple[KnowledgeReconciliationResult | None, StructuredResearchReport]:
        agents = self._agents(state)
        crew = build_knowledge_crew(
            agents,
            max_rpm=self._max_rpm(state),
            step_callback=self._step_callback,
            task_callback=self._task_callback,
            verbose=self._verbose,
        )
        locked = (
            [s.section_id for s in state.evaluation.section_evaluations if s.passed]
            if state.evaluation
            else []
        )
        revision_hint = (
            "; ".join(i.actionable_feedback for i in state.evaluation.issues)
            if state.evaluation and state.evaluation.issues
            else (state.hitl_feedback or "none")
        )
        result = await crew.akickoff(
            inputs={
                "prompt": state.prompt,
                "plan_json": state.plan.model_dump_json() if state.plan else "{}",
                "evidence_json": (
                    state.evidence_bundle.model_dump_json() if state.evidence_bundle else "{}"
                ),
                "analysis_json": (
                    state.analysis_synthesis.model_dump_json()
                    if state.analysis_synthesis
                    else "{}"
                ),
                "locked_sections": ", ".join(locked) or "none",
                "revision_instructions": revision_hint,
            }
        )
        return None, _extract_pydantic(result, StructuredResearchReport, "Knowledge Crew")

    async def run_qa(
        self, state: ResearchFlowState
    ) -> tuple[FactCheckReport | None, EvaluationScorecard]:
        agents = self._agents(state)
        crew = build_qa_crew(
            agents,
            settings=self._settings,
            max_rpm=self._max_rpm(state),
            step_callback=self._step_callback,
            task_callback=self._task_callback,
            verbose=self._verbose,
        )
        result = await crew.akickoff(
            inputs={
                "draft_report_json": (
                    state.draft_report.model_dump_json() if state.draft_report else "{}"
                ),
                "evidence_json": (
                    state.evidence_bundle.model_dump_json() if state.evidence_bundle else "{}"
                ),
                "plan_json": state.plan.model_dump_json() if state.plan else "{}",
                "min_grounding": self._settings.eval_min_grounding_score,
                "min_completeness": self._settings.eval_min_completeness_score,
                "min_consistency": self._settings.eval_min_consistency_score,
                "min_overall": self._settings.eval_min_overall_score,
            }
        )
        return None, _extract_pydantic(result, EvaluationScorecard, "Quality Assurance Crew")


def _is_stagnated(state: ResearchFlowState, latest: EvaluationScorecard) -> bool:
    """Detect zero meaningful score improvement alongside recurring critical/major issues."""
    if len(state.score_history) < 2:
        return False
    prev_score = state.score_history[-2]
    delta = latest.overall_score - prev_score
    current_issue_keys = {
        f"{issue.target_section_id}:{issue.issue_type}"
        for issue in latest.issues
        if issue.severity in ("critical", "major")
    }
    has_recurring = bool(current_issue_keys & set(state.previous_issue_keys))
    return delta < 0.02 and has_recurring


def create_research_flow(
    *,
    executor: CrewExecutor,
    persistence: FlowPersistence | None = None,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> "AutonomousResearchFlow":
    """Instantiate AutonomousResearchFlow bound to a PostgreSQL or in-memory FlowPersistence."""
    return AutonomousResearchFlow(
        executor=executor,
        persistence=persistence or PostgresFlowPersistence(),
        on_event=on_event,
    )


@persist()
class AutonomousResearchFlow(Flow[ResearchFlowState]):
    """Master CrewAI Flow orchestrating planning, 4 Crews, bounded loops, and HITL gates."""

    _skip_auto_memory: bool = True

    def __init__(
        self,
        *,
        executor: CrewExecutor,
        persistence: FlowPersistence | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        super().__init__(persistence=persistence)
        self._executor = executor
        self._on_event = on_event

    def _emit(self, event_type: str, **payload: Any) -> None:
        if self._on_event is not None:
            self._on_event(event_type, {"session_id": self.state.id, **payload})

    @start()
    async def plan_research(self) -> str:
        """Entry point: resume post-HITL if decision already set, else run Planner Agent."""
        if self.state.hitl_gate == "plan_approval" and self.state.hitl_decision == "approved":
            self.state.hitl_gate = "none"
            self.state.stage = "researching"
            return "resume_plan_approved"

        if self.state.hitl_gate == "report_approval" and self.state.hitl_decision == "approved":
            self.state.stage = "finalizing"
            return "resume_report_approved"

        if self.state.hitl_gate == "report_approval" and self.state.hitl_decision == "rejected":
            if self.state.human_revision_iteration < self.state.max_human_revision_iterations:
                self.state.human_revision_iteration += 1
                self.state.hitl_gate = "none"
                self.state.hitl_decision = "pending"
                self.state.stage = "self_correcting"
                self._emit("human_revision_started", iteration=self.state.human_revision_iteration)
                return "trigger_revision"
            self.state.stage = "rejected"
            self._emit("run_rejected", reason="max_human_revisions_reached")
            return "terminal_rejected"

        self.state.stage = "planning"
        self._emit("planning_started")
        self.state.plan = await self._executor.run_planning(self.state)
        self._emit("plan_created", sub_questions=len(self.state.plan.sub_questions))
        return "planned"

    @router(plan_research)
    def route_after_plan(self) -> str:
        if self.state.stage in ("finalizing", "rejected"):
            return str(self.state.stage)
        if self.state.hitl_decision == "approved" and self.state.stage == "researching":
            return "run_research"
        if self.state.stage == "self_correcting":
            return "trigger_revision"
        if self.state.execution_mode == "supervised" and self.state.hitl_decision == "pending":
            self.state.hitl_gate = "plan_approval"
            return "pause_for_plan_approval"
        return "run_research"

    @listen(or_("run_research", "trigger_revision"))
    async def run_research_and_analysis(self) -> None:
        self.state.stage = "researching"
        self._emit("crew_started", crew="research_crew")
        self.state.evidence_bundle = await self._executor.run_research(self.state)

        self.state.stage = "analyzing"
        self._emit("crew_started", crew="analysis_crew")
        self.state.analysis_synthesis = await self._executor.run_analysis(self.state)

    @listen(run_research_and_analysis)
    async def run_knowledge_and_report(self) -> None:
        self.state.stage = "synthesizing"
        self._emit("crew_started", crew="knowledge_crew")
        reconciliation, report = await self._executor.run_knowledge(self.state)
        if reconciliation is not None:
            self.state.knowledge_reconciliation = reconciliation
        self.state.draft_report = report

    @listen(run_knowledge_and_report)
    async def run_quality_assurance(self) -> None:
        self.state.stage = "evaluating"
        self._emit("crew_started", crew="qa_crew")
        fact_check, scorecard = await self._executor.run_qa(self.state)
        if fact_check is not None:
            self.state.fact_check = fact_check
        self.state.evaluation = scorecard
        self.state.score_history.append(scorecard.overall_score)
        self._emit(
            "evaluation_completed",
            passed=scorecard.passed,
            overall_score=scorecard.overall_score,
        )

    @router(run_quality_assurance)
    def route_after_qa(self) -> str:
        scorecard = self.state.evaluation
        assert scorecard is not None

        if scorecard.passed:
            self.state.hitl_gate = "report_approval"
            self.state.hitl_decision = "pending"
            return "pause_for_report_approval"

        if self.state.self_correction_iteration >= self.state.max_self_correction_iterations:
            self.state.escalation_reason = "max_self_correction_reached"
            self.state.hitl_gate = "report_approval"
            self.state.hitl_decision = "pending"
            return "pause_for_report_approval"

        if _is_stagnated(self.state, scorecard):
            self.state.escalation_reason = "revision_stagnation"
            self.state.hitl_gate = "report_approval"
            self.state.hitl_decision = "pending"
            return "pause_for_report_approval"

        self.state.previous_issue_keys = [
            f"{issue.target_section_id}:{issue.issue_type}"
            for issue in scorecard.issues
            if issue.severity in ("critical", "major")
        ]
        self.state.self_correction_iteration += 1
        self.state.stage = "self_correcting"
        self._emit("self_correction_triggered", iteration=self.state.self_correction_iteration)
        return "trigger_revision"

    @listen(or_("pause_for_plan_approval", "pause_for_report_approval"))
    def pause_for_hitl(self) -> ResearchFlowState:
        self.state.stage = "awaiting_approval"
        self._emit(
            "awaiting_approval",
            gate=self.state.hitl_gate,
            escalation_reason=self.state.escalation_reason,
        )
        return cast(ResearchFlowState, self.state)

    @listen("finalizing")
    def finalize_report(self) -> ResearchFlowState:
        self.state.stage = "completed"
        self._emit("run_completed")
        return cast(ResearchFlowState, self.state)

    @listen("rejected")
    def reject_report(self) -> ResearchFlowState:
        self.state.stage = "rejected"
        return cast(ResearchFlowState, self.state)
