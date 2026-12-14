"""Unit tests for all 11 CrewAI agents, 4 Crews, guardrails, and Master Flow routing."""

from types import SimpleNamespace

from crewai import Process
from pydantic import SecretStr

from app.core.config import Settings
from app.orchestration.agents import build_agent_suite
from app.orchestration.crews import (
    build_analysis_crew,
    build_knowledge_crew,
    build_planning_crew,
    build_qa_crew,
    build_research_crew,
    make_qa_consistency_guardrail,
    validate_citation_markers,
)
from app.orchestration.llm_registry import LLMModelRegistry
from app.orchestration.persistence import InMemoryCheckpointBackend, PostgresFlowPersistence
from app.orchestration.research_flow import AutonomousResearchFlow, create_research_flow
from app.orchestration.schemas import (
    AnalysisSynthesis,
    ConsolidatedEvidenceBundle,
    EvaluationIssue,
    EvaluationScorecard,
    EvidenceItem,
    FactCheckReport,
    KnowledgeReconciliationResult,
    ReportSection,
    ResearchPlan,
    SectionEvaluation,
    StructuredResearchReport,
    SubQuestion,
    SynthesizedContentPackage,
)
from app.orchestration.state import ResearchFlowState
from app.orchestration.tool_interfaces import AgentToolset


def _sample_plan() -> ResearchPlan:
    return ResearchPlan(
        objective="Compare Ollama and Groq latency",
        sub_questions=[
            SubQuestion(
                question_id="SQ-1",
                question="What is the throughput difference?",
                target_tracks=["web", "quantitative"],
            )
        ],
        required_tracks=["web", "quantitative"],
    )


def _sample_evidence() -> ConsolidatedEvidenceBundle:
    return ConsolidatedEvidenceBundle(
        items=[
            EvidenceItem(
                citation_id="C-001",
                source_type="web",
                source_ref="https://example.com/bench",
                title="Benchmark Report",
                excerpt="Groq achieves high tokens/sec on Llama 3.3 70B.",
            )
        ],
        coverage_by_subquestion={"SQ-1": ["C-001"]},
    )


def _sample_report() -> StructuredResearchReport:
    return StructuredResearchReport(
        title="Inference Comparison",
        executive_summary="Summary [C-001].",
        methodology="Hybrid research [C-001].",
        sections=[
            ReportSection(
                section_id="sec_1",
                title="Throughput",
                markdown_body="Throughput findings [C-001].",
                citation_ids=["C-001"],
            )
        ],
        citations=_sample_evidence().items,
    )


def _make_scorecard(
    *, passed: bool, score: float, issue_type: str = "missing_citation"
) -> EvaluationScorecard:
    issues = (
        []
        if passed
        else [
            EvaluationIssue(
                issue_id="ISS-1",
                issue_type=issue_type,  # type: ignore[arg-type]
                severity="critical",
                target_section_id="sec_1",
                responsible_agent="web_search_agent",
                claim_or_gap_excerpt="Missing latency citation",
                actionable_feedback="Verify C-001 latency metric.",
                requires_new_evidence=True,
            )
        ]
    )
    return EvaluationScorecard(
        iteration_number=1,
        grounding_score=score,
        completeness_score=score,
        consistency_score=score,
        overall_score=score,
        fact_check_summary={
            "verified": 3,
            "contradicted": 0,
            "unverified_critical": 0 if passed else 1,
        },
        section_evaluations=[
            SectionEvaluation(
                section_id="sec_1",
                section_title="Throughput",
                passed=passed,
                grounding_score=score,
                completeness_score=score,
                issue_ids=["ISS-1"] if not passed else [],
            )
        ],
        issues=issues,
        passed=passed,
        recommended_action="pass_to_hitl" if passed else "auto_revise",
    )


class _FakeCrewExecutor:
    def __init__(self, scorecards: list[EvaluationScorecard]) -> None:
        self.scorecards = list(scorecards)
        self.qa_calls = 0
        self.research_calls = 0

    async def run_planning(self, state: ResearchFlowState) -> ResearchPlan:
        return _sample_plan()

    async def run_research(self, state: ResearchFlowState) -> ConsolidatedEvidenceBundle:
        self.research_calls += 1
        return _sample_evidence()

    async def run_analysis(self, state: ResearchFlowState) -> AnalysisSynthesis:
        return AnalysisSynthesis(technical_findings=["Local vs Cloud trade-off [C-001]"])

    async def run_knowledge(
        self, state: ResearchFlowState
    ) -> tuple[KnowledgeReconciliationResult | None, StructuredResearchReport]:
        return KnowledgeReconciliationResult(), _sample_report()

    async def run_qa(
        self, state: ResearchFlowState
    ) -> tuple[FactCheckReport | None, EvaluationScorecard]:
        idx = min(self.qa_calls, len(self.scorecards) - 1)
        self.qa_calls += 1
        return FactCheckReport(verified_count=1), self.scorecards[idx]


def test_agent_suite_and_four_crews_structure() -> None:
    settings = Settings(
        env="test",
        llm_provider="hybrid",
        groq_api_key=SecretStr("gsk_test_dummy_secret_value"),
    )
    registry = LLMModelRegistry(settings)
    toolset = AgentToolset()

    suite = build_agent_suite(registry=registry, toolset=toolset, hierarchical_research=False)
    assert suite.research_lead.allow_delegation is False
    assert suite.reviewer.allow_delegation is True
    assert suite.web_search.allow_delegation is False
    assert suite.fact_checker.allow_delegation is False

    plan_crew = build_planning_crew(suite)
    std_research = build_research_crew(suite, depth="standard")
    deep_suite = build_agent_suite(registry=registry, toolset=toolset, hierarchical_research=True)
    deep_research = build_research_crew(deep_suite, depth="deep")
    analysis_crew = build_analysis_crew(suite)
    knowledge_crew = build_knowledge_crew(suite)
    qa_crew = build_qa_crew(suite, settings=settings)

    assert len(plan_crew.tasks) == 1
    assert std_research.process == Process.sequential
    assert sum(1 for t in std_research.tasks if t.async_execution) == 3
    assert std_research.tasks[-1].async_execution is False
    assert deep_research.process == Process.hierarchical
    assert deep_research.manager_agent is deep_suite.research_lead
    assert sum(1 for t in analysis_crew.tasks if t.async_execution) == 2
    assert len(knowledge_crew.tasks) == 3
    assert len(qa_crew.tasks) == 2


def test_task_guardrails_reject_uncited_or_contradicted_outputs() -> None:
    settings = Settings(env="test")
    qa_guard = make_qa_consistency_guardrail(settings)

    uncited_pkg = SynthesizedContentPackage(
        sections=[
            ReportSection(
                section_id="sec_1",
                title="Empty",
                markdown_body="Claims without any citations.",
                citation_ids=[],
            )
        ]
    )
    ok_cit, msg_cit = validate_citation_markers(SimpleNamespace(pydantic=uncited_pkg))  # type: ignore[arg-type]
    assert ok_cit is False
    assert "sec_1" in msg_cit

    cited_pkg = SynthesizedContentPackage(
        sections=[
            ReportSection(
                section_id="sec_1",
                title="Cited",
                markdown_body="Grounded claim [C-001].",
                citation_ids=["C-001"],
            )
        ]
    )
    ok_cit2, _ = validate_citation_markers(SimpleNamespace(pydantic=cited_pkg))  # type: ignore[arg-type]
    assert ok_cit2 is True

    bad_scorecard = EvaluationScorecard(
        iteration_number=1,
        grounding_score=0.9,
        completeness_score=0.9,
        consistency_score=0.9,
        overall_score=0.9,
        fact_check_summary={"contradicted": 1, "unverified_critical": 0},
        section_evaluations=[],
        passed=True,
        recommended_action="pass_to_hitl",
    )
    ok_qa, _ = qa_guard(SimpleNamespace(pydantic=bad_scorecard))  # type: ignore[arg-type]
    assert ok_qa is False


async def test_master_flow_supervised_hitl_pause_and_resume() -> None:
    backend = InMemoryCheckpointBackend()
    persistence = PostgresFlowPersistence(backend)

    executor = _FakeCrewExecutor(scorecards=[_make_scorecard(passed=True, score=0.92)])
    events: list[str] = []
    flow = create_research_flow(
        executor=executor,
        persistence=persistence,
        on_event=lambda et, _p: events.append(et),
    )

    # 1. Supervised kickoff pauses at plan_approval and persists state
    await flow.kickoff_async(
        inputs={
            "id": "session-1",
            "workspace_id": "ws-1",
            "prompt": "Compare Ollama and Groq",
            "execution_mode": "supervised",
        }
    )
    assert flow.state.stage == "awaiting_approval"
    assert flow.state.hitl_gate == "plan_approval"
    assert backend.load("session-1") is not None
    assert executor.research_calls == 0

    # 2. Resume after human approves plan -> runs all 4 Crews -> pauses at report_approval
    resumed_flow = create_research_flow(
        executor=executor,
        persistence=persistence,
        on_event=lambda et, _p: events.append(et),
    )
    await resumed_flow.kickoff_async(
        inputs={
            "id": "session-1",
            "hitl_decision": "approved",
        }
    )
    assert resumed_flow.state.stage == "awaiting_approval"
    assert resumed_flow.state.hitl_gate == "report_approval"
    assert resumed_flow.state.draft_report is not None
    assert executor.research_calls == 1

    # 3. Resume after human approves report -> completed
    final_flow = create_research_flow(
        executor=executor,
        persistence=persistence,
        on_event=lambda et, _p: events.append(et),
    )
    await final_flow.kickoff_async(inputs={"id": "session-1", "hitl_decision": "approved"})
    assert final_flow.state.stage == "completed"
    assert "run_completed" in events


async def test_master_flow_self_correction_cap_and_stagnation_breaker() -> None:
    # 1. Test max_self_correction_iterations cap (never loops infinitely)
    improving_but_failing = [
        _make_scorecard(passed=False, score=0.50),
        _make_scorecard(passed=False, score=0.60),
        _make_scorecard(passed=False, score=0.70),
    ]
    exec_cap = _FakeCrewExecutor(scorecards=improving_but_failing)
    flow_cap = AutonomousResearchFlow(
        executor=exec_cap,
        persistence=PostgresFlowPersistence(InMemoryCheckpointBackend()),
    )
    await flow_cap.kickoff_async(
        inputs={
            "id": "session-cap",
            "prompt": "Test cap",
            "execution_mode": "autonomous",
            "max_self_correction_iterations": 2,
        }
    )
    assert flow_cap.state.stage == "awaiting_approval"
    assert flow_cap.state.self_correction_iteration == 2
    assert flow_cap.state.escalation_reason == "max_self_correction_reached"
    assert exec_cap.qa_calls == 3

    # 2. Test stagnation early-exit breaker (delta < 0.02 + recurring critical issue)
    stagnated_scores = [
        _make_scorecard(passed=False, score=0.55),
        _make_scorecard(passed=False, score=0.555),
    ]
    exec_stag = _FakeCrewExecutor(scorecards=stagnated_scores)
    flow_stag = AutonomousResearchFlow(
        executor=exec_stag,
        persistence=PostgresFlowPersistence(InMemoryCheckpointBackend()),
    )
    await flow_stag.kickoff_async(
        inputs={
            "id": "session-stag",
            "prompt": "Test stagnation",
            "execution_mode": "autonomous",
            "max_self_correction_iterations": 4,
        }
    )
    assert flow_stag.state.stage == "awaiting_approval"
    assert flow_stag.state.self_correction_iteration == 1
    assert flow_stag.state.escalation_reason == "revision_stagnation"


async def test_master_flow_hitl_rejection_revision_and_terminal_reject() -> None:
    backend = InMemoryCheckpointBackend()
    persistence = PostgresFlowPersistence(backend)
    executor = _FakeCrewExecutor(scorecards=[_make_scorecard(passed=True, score=0.90)])

    flow = create_research_flow(executor=executor, persistence=persistence)
    await flow.kickoff_async(
        inputs={
            "id": "session-rej",
            "prompt": "Test reject",
            "execution_mode": "autonomous",
            "max_human_revision_iterations": 1,
        }
    )
    assert flow.state.hitl_gate == "report_approval"

    # First rejection triggers 1 human revision cycle
    rev_flow = create_research_flow(executor=executor, persistence=persistence)
    await rev_flow.kickoff_async(
        inputs={
            "id": "session-rej",
            "hitl_decision": "rejected",
            "hitl_feedback": "Expand section 1",
        }
    )
    assert rev_flow.state.human_revision_iteration == 1
    assert rev_flow.state.stage == "awaiting_approval"
    assert executor.research_calls == 2

    # Second rejection exceeds cap -> terminal rejected
    term_flow = create_research_flow(executor=executor, persistence=persistence)
    await term_flow.kickoff_async(inputs={"id": "session-rej", "hitl_decision": "rejected"})
    assert term_flow.state.stage == "rejected"
