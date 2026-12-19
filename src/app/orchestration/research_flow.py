"""Master CrewAI Flow coordinating all 4 Crews, self-correction bounds, and HITL gates."""

import json
from collections.abc import Callable
from typing import Any, Protocol, cast, runtime_checkable

import structlog
from crewai.crews.crew_output import CrewOutput
from crewai.flow.flow import Flow, listen, or_, router, start
from crewai.flow.persistence import FlowPersistence, persist
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.orchestration.agents import AgentSuite, build_agent_suite
from app.orchestration.crews import (
    PartialRegenerationPackage,
    TargetedEvidenceOutput,
    build_analysis_crew,
    build_knowledge_crew,
    build_partial_regeneration_crew,
    build_planning_crew,
    build_qa_crew,
    build_research_crew,
    build_targeted_analysis_crew,
    build_targeted_evidence_crew,
)
from app.orchestration.llm_registry import LLMModelRegistry
from app.orchestration.persistence import PostgresFlowPersistence
from app.orchestration.qa_engine import enforce_scorecard_policy, run_deterministic_qa_checks
from app.orchestration.revision import (
    RevisionTriagePlan,
    build_human_feedback_issues,
    is_revision_stagnated,
    merge_evidence_items,
    merge_partial_patches,
    triage_revision_issues,
)
from app.orchestration.schemas import (
    AnalysisSynthesis,
    ConsolidatedEvidenceBundle,
    EvaluationIssue,
    EvaluationScorecard,
    EvidenceItem,
    FactCheckReport,
    KnowledgeReconciliationResult,
    ResearchPlan,
    ResponsibleAgentRole,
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


@runtime_checkable
class TargetedCrewExecutor(CrewExecutor, Protocol):
    """Extended CrewExecutor supporting Layer 07 targeted evidence & partial regeneration."""

    async def run_targeted_evidence(
        self,
        state: ResearchFlowState,
        agent_role: ResponsibleAgentRole,
        issues: list[EvaluationIssue],
    ) -> list[EvidenceItem]: ...

    async def run_targeted_analysis(
        self,
        state: ResearchFlowState,
        issues: list[EvaluationIssue],
    ) -> AnalysisSynthesis: ...

    async def run_partial_regeneration(
        self,
        state: ResearchFlowState,
        triage: RevisionTriagePlan,
    ) -> PartialRegenerationPackage: ...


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

    async def run_targeted_evidence(
        self,
        state: ResearchFlowState,
        agent_role: ResponsibleAgentRole,
        issues: list[EvaluationIssue],
    ) -> list[EvidenceItem]:
        agents = self._agents(state)
        crew = build_targeted_evidence_crew(
            agents,
            target_agent_role=agent_role,
            max_rpm=self._max_rpm(state),
            step_callback=self._step_callback,
            task_callback=self._task_callback,
            verbose=self._verbose,
        )
        queries = [q for issue in issues for q in issue.suggested_queries]
        result = await crew.akickoff(
            inputs={
                "issues_json": json.dumps([i.model_dump(mode="json") for i in issues]),
                "suggested_queries": ", ".join(queries) or state.prompt,
                "attached_document_ids": ", ".join(state.attached_document_ids) or "none",
            }
        )
        return _extract_pydantic(result, TargetedEvidenceOutput, "Targeted Evidence Crew").items

    async def run_targeted_analysis(
        self,
        state: ResearchFlowState,
        issues: list[EvaluationIssue],
    ) -> AnalysisSynthesis:
        agents = self._agents(state)
        crew = build_targeted_analysis_crew(
            agents,
            max_rpm=self._max_rpm(state),
            step_callback=self._step_callback,
            task_callback=self._task_callback,
            verbose=self._verbose,
        )
        result = await crew.akickoff(
            inputs={
                "issues_json": json.dumps([i.model_dump(mode="json") for i in issues]),
                "evidence_json": (
                    state.evidence_bundle.model_dump_json() if state.evidence_bundle else "{}"
                ),
            }
        )
        return _extract_pydantic(result, AnalysisSynthesis, "Targeted Analysis Crew")

    async def run_partial_regeneration(
        self,
        state: ResearchFlowState,
        triage: RevisionTriagePlan,
    ) -> PartialRegenerationPackage:
        agents = self._agents(state)
        crew = build_partial_regeneration_crew(
            agents,
            max_rpm=self._max_rpm(state),
            step_callback=self._step_callback,
            task_callback=self._task_callback,
            verbose=self._verbose,
        )
        failing_sections = (
            [
                sec.model_dump(mode="json")
                for sec in state.draft_report.sections
                if sec.section_id in set(triage.failing_section_ids)
            ]
            if state.draft_report is not None
            else []
        )
        result = await crew.akickoff(
            inputs={
                "failing_sections_json": json.dumps(failing_sections),
                "issues_json": json.dumps(
                    [i.model_dump(mode="json") for i in state.active_revision_issues]
                ),
                "locked_sections": ", ".join(triage.locked_section_ids) or "none",
                "evidence_json": (
                    state.evidence_bundle.model_dump_json() if state.evidence_bundle else "{}"
                ),
                "analysis_json": (
                    state.analysis_synthesis.model_dump_json()
                    if state.analysis_synthesis
                    else "{}"
                ),
            }
        )
        return _extract_pydantic(
            result, PartialRegenerationPackage, "Partial Regeneration Crew"
        )


def create_research_flow(
    *,
    executor: CrewExecutor,
    persistence: FlowPersistence | None = None,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
    settings: Settings | None = None,
) -> "AutonomousResearchFlow":
    """Instantiate AutonomousResearchFlow bound to a PostgreSQL or in-memory FlowPersistence."""
    return AutonomousResearchFlow(
        executor=executor,
        persistence=persistence or PostgresFlowPersistence(),
        on_event=on_event,
        settings=settings,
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
        settings: Settings | None = None,
    ) -> None:
        super().__init__(persistence=persistence)
        self._executor = executor
        self._on_event = on_event
        self._settings = settings or get_settings()

    def _emit(self, event_type: str, **payload: Any) -> None:
        if self._on_event is not None:
            self._on_event(event_type, {"session_id": self.state.id, **payload})

    def _supports_targeted_revision(self) -> bool:
        return (
            isinstance(self._executor, TargetedCrewExecutor)
            and self.state.draft_report is not None
        )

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
            if self.state.hitl_rejection_mode == "terminal_reject":
                self.state.stage = "rejected"
                self._emit("run_rejected", reason="terminal_reject")
                return "terminal_rejected"
            if self.state.human_revision_iteration < self.state.max_human_revision_iterations:
                self.state.human_revision_iteration += 1
                self.state.hitl_gate = "none"
                self.state.hitl_decision = "pending"
                self.state.hitl_rejection_mode = "none"
                self.state.stage = "self_correcting"
                self.state.active_revision_issues = build_human_feedback_issues(
                    feedback=self.state.hitl_feedback or "",
                    report=self.state.draft_report,
                )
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
            return (
                "trigger_targeted_revision"
                if self._supports_targeted_revision()
                else "trigger_revision"
            )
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
        if self.state.draft_report is not None:
            self.state.report_version += 1
        self.state.draft_report = report

    @router(run_knowledge_and_report)
    def route_after_knowledge(self) -> str:
        return "recheck_qa"

    @listen("trigger_targeted_revision")
    async def run_targeted_revision(self) -> None:
        """Execute Layer 07 targeted evidence/analysis & partial section regeneration."""
        assert isinstance(self._executor, TargetedCrewExecutor)
        assert self.state.draft_report is not None

        self.state.stage = "self_correcting"
        triage = triage_revision_issues(
            scorecard=self.state.evaluation,
            report=self.state.draft_report,
            extra_issues=self.state.active_revision_issues,
        )
        self.state.locked_section_ids = triage.locked_section_ids
        self._emit(
            "targeted_revision_started",
            locked_sections=triage.locked_section_ids,
            failing_sections=triage.failing_section_ids,
        )

        newly_gathered: list[EvidenceItem] = []
        for agent_role, role_issues in triage.evidence_issues_by_agent.items():
            items = await self._executor.run_targeted_evidence(
                self.state, agent_role, role_issues
            )
            newly_gathered.extend(items)
        if newly_gathered:
            self.state.evidence_bundle = merge_evidence_items(
                self.state.evidence_bundle, newly_gathered
            )

        if triage.analysis_issues:
            self.state.analysis_synthesis = await self._executor.run_targeted_analysis(
                self.state, triage.analysis_issues
            )

        patch_pkg = await self._executor.run_partial_regeneration(self.state, triage)
        self.state.draft_report = merge_partial_patches(
            report=self.state.draft_report,
            patches=patch_pkg.patches,
            locked_section_ids=triage.locked_section_ids,
            new_evidence_items=newly_gathered,
            updated_executive_summary=patch_pkg.updated_executive_summary,
        )
        if patch_pkg.new_candidate_claims:
            merged_claims = [
                *self.state.draft_report.candidate_claims,
                *patch_pkg.new_candidate_claims,
            ]
            self.state.draft_report = self.state.draft_report.model_copy(
                update={"candidate_claims": merged_claims}
            )
        self.state.report_version += 1
        self._emit(
            "targeted_revision_completed",
            report_version=self.state.report_version,
            patched_sections=[p.section_id for p in patch_pkg.patches],
        )

    @router(run_targeted_revision)
    def route_after_targeted_revision(self) -> str:
        return "recheck_qa"

    @listen("recheck_qa")
    async def run_quality_assurance(self) -> None:
        self.state.stage = "evaluating"
        self._emit("crew_started", crew="qa_crew")
        fact_check, raw_scorecard = await self._executor.run_qa(self.state)
        if fact_check is not None:
            self.state.fact_check = fact_check

        if self.state.draft_report is not None:
            det_result = run_deterministic_qa_checks(
                report=self.state.draft_report,
                evidence_bundle=self.state.evidence_bundle,
                plan=self.state.plan,
            )
            scorecard = enforce_scorecard_policy(
                scorecard=raw_scorecard,
                det_result=det_result,
                settings=self._settings,
                iteration_number=self.state.self_correction_iteration + 1,
            )
        else:
            scorecard = raw_scorecard

        self.state.evaluation = scorecard
        self.state.score_history.append(scorecard.overall_score)
        self.state.scorecard_history.append(scorecard)
        self._emit(
            "evaluation_completed",
            passed=scorecard.passed,
            overall_score=scorecard.overall_score,
            iteration=scorecard.iteration_number,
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
            self._emit("escalation_triggered", reason=self.state.escalation_reason)
            return "pause_for_report_approval"

        if is_revision_stagnated(
            score_history=self.state.score_history,
            previous_issue_keys=self.state.previous_issue_keys,
            latest=scorecard,
        ):
            self.state.escalation_reason = "revision_stagnation"
            self.state.hitl_gate = "report_approval"
            self.state.hitl_decision = "pending"
            self._emit("escalation_triggered", reason=self.state.escalation_reason)
            return "pause_for_report_approval"

        triage = triage_revision_issues(
            scorecard=scorecard,
            report=self.state.draft_report,
        )
        self.state.locked_section_ids = triage.locked_section_ids
        self.state.active_revision_issues = list(scorecard.issues)
        self.state.previous_issue_keys = [
            f"{issue.target_section_id}:{issue.issue_type}"
            for issue in scorecard.issues
            if issue.severity in ("critical", "major")
        ]
        self.state.self_correction_iteration += 1
        self.state.stage = "self_correcting"
        self._emit(
            "self_correction_triggered",
            iteration=self.state.self_correction_iteration,
            locked_sections=triage.locked_section_ids,
        )
        return (
            "trigger_targeted_revision"
            if self._supports_targeted_revision()
            else "trigger_revision"
        )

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
