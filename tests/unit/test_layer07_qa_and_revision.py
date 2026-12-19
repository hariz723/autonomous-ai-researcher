"""Unit tests for Layer 07 deterministic QA, targeted revision, HITLService, and Watchdog."""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, ValidationAppError
from app.db.models.user import User
from app.orchestration.crews import PartialRegenerationPackage
from app.orchestration.persistence import InMemoryCheckpointBackend, PostgresFlowPersistence
from app.orchestration.qa_engine import (
    compute_weighted_overall_score,
    enforce_scorecard_policy,
    run_deterministic_qa_checks,
)
from app.orchestration.research_flow import AutonomousResearchFlow
from app.orchestration.revision import (
    RevisionTriagePlan,
    build_human_feedback_issues,
    merge_evidence_items,
    merge_partial_patches,
    triage_revision_issues,
)
from app.orchestration.schemas import (
    AnalysisSynthesis,
    CandidateKnowledgeClaim,
    ConsolidatedEvidenceBundle,
    EvaluationIssue,
    EvaluationScorecard,
    EvidenceItem,
    FactCheckReport,
    KnowledgeReconciliationResult,
    PartialSectionPatch,
    ReportSection,
    ResearchPlan,
    ResponsibleAgentRole,
    SectionEvaluation,
    StructuredResearchReport,
    SubQuestion,
)
from app.orchestration.state import ResearchFlowState
from app.services.hitl_service import HITLDecisionInput, HITLService, HITLWatchdog
from app.services.knowledge_service import KnowledgeCommitResult


def _sample_plan() -> ResearchPlan:
    return ResearchPlan(
        objective="Audit Qdrant RAG and HITL governance",
        sub_questions=[
            SubQuestion(
                question_id="SQ-1",
                question="How does hybrid retrieval filter tenants?",
                target_tracks=["rag"],
                required=True,
            ),
            SubQuestion(
                question_id="SQ-2",
                question="How are self-correction loops bounded?",
                target_tracks=["technical"],
                required=True,
            ),
        ],
        required_tracks=["rag", "technical"],
    )


def _sample_evidence() -> ConsolidatedEvidenceBundle:
    return ConsolidatedEvidenceBundle(
        items=[
            EvidenceItem(
                citation_id="C-001",
                source_type="document",
                source_ref="doc-1",
                title="RAG Spec",
                excerpt="Qdrant enforces workspace_id payload filters before RRF fusion.",
            )
        ],
        coverage_by_subquestion={"SQ-1": ["C-001"], "SQ-2": ["C-001"]},
    )


def test_deterministic_qa_checks_and_policy_enforcement() -> None:
    settings = Settings(env="test", eval_max_contradicted_claims=0, eval_max_unverified_critical=0)
    plan = _sample_plan()
    evidence = _sample_evidence()

    bad_report = StructuredResearchReport(
        title="Audit",
        executive_summary="Summary with dangling [C-999].",
        methodology="Systematic review [C-001].",
        sections=[
            ReportSection(
                section_id="sec_1",
                title="Tenant Isolation",
                markdown_body="Qdrant enforces workspace_id filters cleanly [C-001].",
                citation_ids=["C-001"],
            ),
            ReportSection(
                section_id="sec_2",
                title="Loop Bounds",
                markdown_body="TBD",  # short + placeholder + uncited!
                citation_ids=[],
            ),
        ],
        citations=evidence.items,
    )

    det = run_deterministic_qa_checks(report=bad_report, evidence_bundle=evidence, plan=plan)
    assert "C-999" in det.dangling_citations
    assert "sec_2" in det.uncited_sections
    assert "sec_2" in det.incomplete_sections
    assert det.has_blockers is True

    # Even if an LLM reviewer returned passed=True, Python policy forces passed=False
    optimistic_llm_scorecard = EvaluationScorecard(
        iteration_number=1,
        grounding_score=0.95,
        completeness_score=0.95,
        consistency_score=0.95,
        overall_score=0.95,
        fact_check_summary={"verified": 2, "contradicted": 0, "unverified_critical": 0},
        section_evaluations=[
            SectionEvaluation(
                section_id="sec_1",
                section_title="Tenant Isolation",
                passed=True,
                grounding_score=0.95,
                completeness_score=0.95,
            ),
            SectionEvaluation(
                section_id="sec_2",
                section_title="Loop Bounds",
                passed=True,
                grounding_score=0.90,
                completeness_score=0.90,
            ),
        ],
        passed=True,
        recommended_action="pass_to_hitl",
    )
    enforced = enforce_scorecard_policy(
        scorecard=optimistic_llm_scorecard,
        det_result=det,
        settings=settings,
        iteration_number=1,
    )
    assert enforced.passed is False
    assert enforced.fact_check_summary["dangling_citations"] == 1
    assert enforced.section_evaluations[0].passed is True
    assert enforced.section_evaluations[1].passed is False
    assert "eval_min_overall_score" in enforced.thresholds_applied
    assert compute_weighted_overall_score(
        grounding_score=0.80, completeness_score=0.80, consistency_score=0.80
    ) == 0.8


def test_targeted_triage_and_locked_section_patch_merging() -> None:
    report = StructuredResearchReport(
        title="Audit",
        executive_summary="Exec summary [C-001].",
        methodology="Method [C-001].",
        sections=[
            ReportSection(
                section_id="sec_1",
                title="Locked Section",
                markdown_body="Immutable validated content [C-001].",
                citation_ids=["C-001"],
            ),
            ReportSection(
                section_id="sec_2",
                title="Failing Section",
                markdown_body="Weak claim needing citations.",
                citation_ids=[],
            ),
        ],
        citations=_sample_evidence().items,
    )
    scorecard = EvaluationScorecard(
        iteration_number=1,
        grounding_score=0.60,
        completeness_score=0.70,
        consistency_score=0.85,
        overall_score=0.69,
        fact_check_summary={"verified": 1, "contradicted": 0, "unverified_critical": 1},
        section_evaluations=[
            SectionEvaluation(
                section_id="sec_1",
                section_title="Locked Section",
                passed=True,
                grounding_score=0.95,
                completeness_score=0.95,
            ),
            SectionEvaluation(
                section_id="sec_2",
                section_title="Failing Section",
                passed=False,
                grounding_score=0.40,
                completeness_score=0.50,
                issue_ids=["ISS-1"],
            ),
        ],
        issues=[
            EvaluationIssue(
                issue_id="ISS-1",
                issue_type="missing_citation",
                severity="critical",
                target_section_id="sec_2",
                responsible_agent="rag_retrieval_agent",
                claim_or_gap_excerpt="Missing citation on loop bounds.",
                actionable_feedback="Retrieve loop cap documentation.",
                suggested_queries=["MAX_SELF_CORRECTION_ITERATIONS"],
                requires_new_evidence=True,
            )
        ],
        passed=False,
        recommended_action="auto_revise",
    )

    triage = triage_revision_issues(scorecard=scorecard, report=report)
    assert triage.locked_section_ids == ["sec_1"]
    assert triage.failing_section_ids == ["sec_2"]
    assert "rag_retrieval_agent" in triage.evidence_issues_by_agent

    new_item = EvidenceItem(
        citation_id="C-002",
        source_type="document",
        source_ref="doc-2",
        title="Layer 07 Spec",
        excerpt="MAX_SELF_CORRECTION_ITERATIONS defaults to 2.",
    )
    merged_bundle = merge_evidence_items(_sample_evidence(), [new_item, new_item])
    assert len(merged_bundle.items) == 2

    # Even if a rogue patch targets locked sec_1, merge_partial_patches refuses to overwrite it
    rogue_patch = PartialSectionPatch(
        section_id="sec_1",
        updated_markdown_body="Overwritten maliciously",
        updated_citation_ids=["C-002"],
    )
    valid_patch = PartialSectionPatch(
        section_id="sec_2",
        updated_markdown_body="Self-correction caps iterations at 2 [C-002].",
        updated_citation_ids=["C-002"],
    )
    patched = merge_partial_patches(
        report=report,
        patches=[rogue_patch, valid_patch],
        locked_section_ids=triage.locked_section_ids,
        new_evidence_items=[new_item],
    )
    assert patched.sections[0].markdown_body == "Immutable validated content [C-001]."
    assert patched.sections[1].markdown_body == "Self-correction caps iterations at 2 [C-002]."
    assert {c.citation_id for c in patched.citations} == {"C-001", "C-002"}

    human_issues = build_human_feedback_issues(
        feedback="Fix Failing Section numbers", report=report
    )
    assert [i.target_section_id for i in human_issues] == ["sec_2"]


class _TargetedFakeExecutor:
    """Fake TargetedCrewExecutor verifying partial regeneration skips full re-runs."""

    def __init__(self) -> None:
        self.full_research_calls = 0
        self.targeted_evidence_calls: list[ResponsibleAgentRole] = []
        self.partial_regen_triages: list[RevisionTriagePlan] = []
        self.qa_calls = 0

    async def run_planning(self, state: ResearchFlowState) -> ResearchPlan:
        return _sample_plan()

    async def run_research(self, state: ResearchFlowState) -> ConsolidatedEvidenceBundle:
        self.full_research_calls += 1
        return _sample_evidence()

    async def run_analysis(self, state: ResearchFlowState) -> AnalysisSynthesis:
        return AnalysisSynthesis(technical_findings=["Initial findings [C-001]"])

    async def run_knowledge(
        self, state: ResearchFlowState
    ) -> tuple[KnowledgeReconciliationResult | None, StructuredResearchReport]:
        return (
            KnowledgeReconciliationResult(),
            StructuredResearchReport(
                title="Governance Audit",
                executive_summary="Summary [C-001].",
                methodology="Methodology [C-001].",
                sections=[
                    ReportSection(
                        section_id="sec_1",
                        title="Tenant Isolation",
                        markdown_body="Qdrant enforces workspace_id isolation cleanly [C-001].",
                        citation_ids=["C-001"],
                    ),
                    ReportSection(
                        section_id="sec_2",
                        title="Loop Bounds",
                        markdown_body="Uncited draft claim on loop caps.",
                        citation_ids=[],
                    ),
                ],
                citations=_sample_evidence().items,
                candidate_claims=[
                    CandidateKnowledgeClaim(
                        claim_text="Qdrant enforces workspace isolation.",
                        topic="RAG",
                        supporting_citation_ids=["C-001"],
                        confidence=0.95,
                    )
                ],
            ),
        )

    async def run_qa(
        self, state: ResearchFlowState
    ) -> tuple[FactCheckReport | None, EvaluationScorecard]:
        self.qa_calls += 1
        if self.qa_calls == 1:
            return (
                FactCheckReport(verified_count=1, unverified_critical_count=1),
                EvaluationScorecard(
                    iteration_number=1,
                    grounding_score=0.55,
                    completeness_score=0.70,
                    consistency_score=0.85,
                    overall_score=0.6625,
                    fact_check_summary={
                        "verified": 1,
                        "contradicted": 0,
                        "unverified_critical": 1,
                    },
                    section_evaluations=[
                        SectionEvaluation(
                            section_id="sec_1",
                            section_title="Tenant Isolation",
                            passed=True,
                            grounding_score=0.95,
                            completeness_score=0.95,
                        ),
                        SectionEvaluation(
                            section_id="sec_2",
                            section_title="Loop Bounds",
                            passed=False,
                            grounding_score=0.20,
                            completeness_score=0.40,
                            issue_ids=["ISS-2"],
                        ),
                    ],
                    issues=[
                        EvaluationIssue(
                            issue_id="ISS-2",
                            issue_type="missing_citation",
                            severity="critical",
                            target_section_id="sec_2",
                            responsible_agent="rag_retrieval_agent",
                            claim_or_gap_excerpt="Uncited claim on loop caps.",
                            actionable_feedback="Cite loop cap spec.",
                            suggested_queries=["MAX_SELF_CORRECTION_ITERATIONS"],
                            requires_new_evidence=True,
                        )
                    ],
                    passed=False,
                    recommended_action="auto_revise",
                ),
            )
        return (
            FactCheckReport(verified_count=2),
            EvaluationScorecard(
                iteration_number=2,
                grounding_score=0.92,
                completeness_score=0.90,
                consistency_score=0.95,
                overall_score=0.92,
                fact_check_summary={"verified": 2, "contradicted": 0, "unverified_critical": 0},
                section_evaluations=[
                    SectionEvaluation(
                        section_id="sec_1",
                        section_title="Tenant Isolation",
                        passed=True,
                        grounding_score=0.95,
                        completeness_score=0.95,
                    ),
                    SectionEvaluation(
                        section_id="sec_2",
                        section_title="Loop Bounds",
                        passed=True,
                        grounding_score=0.90,
                        completeness_score=0.90,
                    ),
                ],
                passed=True,
                recommended_action="pass_to_hitl",
            ),
        )

    async def run_targeted_evidence(
        self,
        state: ResearchFlowState,
        agent_role: ResponsibleAgentRole,
        issues: list[EvaluationIssue],
    ) -> list[EvidenceItem]:
        self.targeted_evidence_calls.append(agent_role)
        return [
            EvidenceItem(
                citation_id="C-002",
                source_type="document",
                source_ref="doc-2",
                title="Layer 07 Spec",
                excerpt="MAX_SELF_CORRECTION_ITERATIONS defaults to 2.",
            )
        ]

    async def run_targeted_analysis(
        self,
        state: ResearchFlowState,
        issues: list[EvaluationIssue],
    ) -> AnalysisSynthesis:
        return state.analysis_synthesis or AnalysisSynthesis()

    async def run_partial_regeneration(
        self,
        state: ResearchFlowState,
        triage: RevisionTriagePlan,
    ) -> PartialRegenerationPackage:
        self.partial_regen_triages.append(triage)
        return PartialRegenerationPackage(
            patches=[
                PartialSectionPatch(
                    section_id="sec_2",
                    updated_markdown_body="Self-correction iterations are capped at 2 [C-002].",
                    updated_citation_ids=["C-002"],
                )
            ]
        )


@pytest.mark.asyncio
async def test_flow_executes_targeted_partial_regeneration_and_terminal_reject() -> None:
    backend = InMemoryCheckpointBackend()
    persistence = PostgresFlowPersistence(backend)
    executor = _TargetedFakeExecutor()
    events: list[str] = []

    flow = AutonomousResearchFlow(
        executor=executor,
        persistence=persistence,
        on_event=lambda et, _p: events.append(et),
        settings=Settings(env="test"),
    )
    await flow.kickoff_async(
        inputs={
            "id": "sess-targeted",
            "workspace_id": "ws-1",
            "prompt": "Audit Qdrant RAG and HITL",
            "execution_mode": "autonomous",
        }
    )

    assert flow.state.stage == "awaiting_approval"
    assert flow.state.hitl_gate == "report_approval"
    assert flow.state.self_correction_iteration == 1
    assert flow.state.report_version == 2
    assert executor.full_research_calls == 1  # Never re-ran full Research Crew!
    assert executor.targeted_evidence_calls == ["rag_retrieval_agent"]
    assert executor.partial_regen_triages[0].locked_section_ids == ["sec_1"]
    assert executor.partial_regen_triages[0].failing_section_ids == ["sec_2"]
    assert flow.state.draft_report is not None
    assert "workspace_id isolation cleanly" in flow.state.draft_report.sections[0].markdown_body
    assert "[C-002]" in flow.state.draft_report.sections[1].markdown_body
    assert "targeted_revision_completed" in events

    # Explicit terminal_reject bypasses human revision cycle
    term_flow = AutonomousResearchFlow(
        executor=executor,
        persistence=persistence,
        on_event=lambda et, _p: events.append(et),
        settings=Settings(env="test"),
    )
    await term_flow.kickoff_async(
        inputs={
            "id": "sess-targeted",
            "hitl_decision": "rejected",
            "hitl_rejection_mode": "terminal_reject",
        }
    )
    assert term_flow.state.stage == "rejected"
    assert "run_rejected" in events


@pytest.mark.asyncio
async def test_hitl_service_rbac_optimistic_lock_revision_cap_and_watchdog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    reviewer_id = uuid.uuid4()
    session_id = uuid.uuid4()
    request_id = uuid.uuid4()
    report_id = uuid.uuid4()

    session_obj = SimpleNamespace(
        id=session_id,
        request_id=request_id,
        workspace_id=ws_id,
        status="awaiting_approval",
        current_stage="awaiting_approval",
        version=3,
        human_revision_count=0,
        research_plan_json=None,
        updated_at=datetime.now(UTC) - timedelta(hours=40),
    )
    request_obj = SimpleNamespace(
        id=request_id, workspace_id=ws_id, user_id=owner_id, prompt="Test", status="active"
    )
    report_obj = SimpleNamespace(
        id=report_id,
        session_id=session_id,
        workspace_id=ws_id,
        version=1,
        approval_status="pending_approval",
    )
    checkpoint_obj = SimpleNamespace(
        session_id=session_id,
        state_payload=ResearchFlowState(
            id=str(session_id),
            workspace_id=str(ws_id),
            prompt="Test",
            hitl_gate="report_approval",
            draft_report=StructuredResearchReport(
                title="T",
                executive_summary="S [C-001].",
                methodology="M [C-001].",
                sections=[
                    ReportSection(
                        section_id="sec_1",
                        title="Findings",
                        markdown_body="Verified [C-001].",
                        citation_ids=["C-001"],
                    )
                ],
                citations=_sample_evidence().items,
                candidate_claims=[
                    CandidateKnowledgeClaim(
                        claim_text="Claim 1",
                        topic="Topic",
                        supporting_citation_ids=["C-001"],
                    )
                ],
            ),
        ).model_dump(mode="json"),
    )
    events_log: list[tuple[str, dict[str, Any]]] = []
    approvals_log: list[dict[str, Any]] = []
    enqueued: list[dict[str, Any]] = []

    class _FakeResRepo:
        def __init__(self, _db: Any) -> None:
            pass

        async def get_session(self, sid: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            return session_obj if sid == session_id else None

        async def get_request(self, rid: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            return request_obj if rid == request_id else None

        async def get_latest_checkpoint(self, sid: uuid.UUID) -> Any:
            return checkpoint_obj

        async def transition_session_optimistic(
            self,
            sid: uuid.UUID,
            *,
            workspace_id: uuid.UUID,
            expected_status: str,
            expected_version: int,
            new_status: str,
            new_stage: str | None = None,
            increment_human_revision: bool = False,
        ) -> Any:
            if session_obj.status != expected_status or session_obj.version != expected_version:
                raise ConflictError("Version conflict")
            session_obj.status = new_status
            session_obj.current_stage = new_stage or new_status
            session_obj.version += 1
            if increment_human_revision:
                session_obj.human_revision_count += 1
            return session_obj

        async def update_request_status(
            self, rid: uuid.UUID, *, workspace_id: uuid.UUID, status: str
        ) -> Any:
            request_obj.status = status
            return request_obj

        async def save_checkpoint(
            self, sid: uuid.UUID, *, method_name: str, state_payload: dict[str, Any]
        ) -> Any:
            checkpoint_obj.state_payload = state_payload
            return checkpoint_obj

        async def append_run_event(
            self, *, session_id: uuid.UUID, event_type: str, payload_json: dict[str, Any]
        ) -> Any:
            events_log.append((event_type, payload_json))
            return SimpleNamespace(seq=len(events_log))

        async def list_stale_awaiting_approval_sessions(
            self, *, updated_before: datetime, limit: int = 100
        ) -> list[Any]:
            return [session_obj] if session_obj.status == "awaiting_approval" else []

    class _FakeQualRepo:
        def __init__(self, _db: Any) -> None:
            pass

        async def get_latest_session_report(
            self, sid: uuid.UUID, *, workspace_id: uuid.UUID
        ) -> Any:
            return report_obj

        async def update_report_approval_optimistic(
            self,
            rid: uuid.UUID,
            *,
            workspace_id: uuid.UUID,
            expected_version: int,
            approval_status: str,
        ) -> Any:
            report_obj.approval_status = approval_status
            report_obj.version += 1
            return report_obj

        async def record_approval_decision(self, **kwargs: Any) -> Any:
            approvals_log.append(kwargs)
            return SimpleNamespace(decision=kwargs["decision"])

    class _FakeDB:
        async def commit(self) -> None:
            return None

    class _FakeRedis:
        async def enqueue_job(self, q: str, payload: dict[str, Any]) -> None:
            enqueued.append(payload)

    class _FakeKnowledgeSvc:
        def __init__(self) -> None:
            self.committed = 0

        async def commit_verified_claims(self, **kwargs: Any) -> KnowledgeCommitResult:
            self.committed += len(kwargs["claims"])
            return KnowledgeCommitResult(
                committed_count=len(kwargs["claims"]), entry_ids=[uuid.uuid4()]
            )

    monkeypatch.setattr("app.services.hitl_service.ResearchRepository", _FakeResRepo)
    monkeypatch.setattr("app.services.hitl_service.QualityRepository", _FakeQualRepo)

    owner = User(
        id=owner_id, email="owner@t.local", full_name="Owner", password_hash="h", role="researcher"
    )
    reviewer = User(
        id=reviewer_id, email="rev@t.local", full_name="Rev", password_hash="h", role="reviewer"
    )

    # 1. Self-approval blocked when allow_self_approval=False
    strict_settings = Settings(env="test", allow_self_approval=False, max_hitl_revisions=1)
    k_svc = _FakeKnowledgeSvc()
    svc_strict = HITLService(
        db_session=_FakeDB(),  # type: ignore[arg-type]
        settings=strict_settings,
        redis_coordinator=_FakeRedis(),  # type: ignore[arg-type]
        knowledge_service=k_svc,  # type: ignore[arg-type]
    )
    with pytest.raises(ForbiddenError):
        await svc_strict.submit_decision(
            workspace_id=ws_id,
            session_id=session_id,
            actor=owner,
            payload=HITLDecisionInput(
                gate_type="report_approval", decision="approved", expected_version=3
            ),
        )

    # 2. Stale expected_version -> 409 ConflictError
    with pytest.raises(ConflictError, match="version conflict"):
        await svc_strict.submit_decision(
            workspace_id=ws_id,
            session_id=session_id,
            actor=reviewer,
            payload=HITLDecisionInput(
                gate_type="report_approval", decision="approved", expected_version=2
            ),
        )

    # 3. Missing feedback on rejection -> 422 ValidationAppError
    with pytest.raises(ValidationAppError):
        await svc_strict.submit_decision(
            workspace_id=ws_id,
            session_id=session_id,
            actor=reviewer,
            payload=HITLDecisionInput(
                gate_type="report_approval",
                decision="rejected",
                rejection_mode="request_revision",
                feedback="   ",
                expected_version=3,
            ),
        )

    # 4. Watchdog emits reminder once at 50% window (40h >= 36h)
    wd = HITLWatchdog(db_session=_FakeDB(), settings=strict_settings)  # type: ignore[arg-type]
    sweep1 = await wd.sweep_timeouts()
    assert sweep1.reminders_sent == 1
    sweep2 = await wd.sweep_timeouts()
    assert sweep2.reminders_sent == 0  # idempotent!

    # 5. Knowledge commit blocked before approval
    with pytest.raises(ConflictError, match="blocked"):
        await svc_strict.commit_approved_knowledge(
            workspace_id=ws_id,
            session_id=session_id,
            state=ResearchFlowState.model_validate(checkpoint_obj.state_payload),
        )

    # 6. Revision cap reached (human_revision_count=1 == max_hitl_revisions=1) -> 409
    session_obj.human_revision_count = 1
    with pytest.raises(ConflictError, match="Maximum HITL revisions"):
        await svc_strict.submit_decision(
            workspace_id=ws_id,
            session_id=session_id,
            actor=reviewer,
            payload=HITLDecisionInput(
                gate_type="report_approval",
                decision="rejected",
                rejection_mode="request_revision",
                feedback="Try again",
                expected_version=3,
            ),
        )

    # 7. Approval succeeds -> report approved -> knowledge commit succeeds
    outcome = await svc_strict.submit_decision(
        workspace_id=ws_id,
        session_id=session_id,
        actor=reviewer,
        payload=HITLDecisionInput(
            gate_type="report_approval",
            decision="approved",
            feedback="Looks great",
            expected_version=3,
        ),
    )
    assert outcome.status == "finalizing"
    assert outcome.report_approval_status == "approved"
    assert outcome.enqueued_resume is True
    assert len(enqueued) == 1

    commit_res = await svc_strict.commit_approved_knowledge(
        workspace_id=ws_id,
        session_id=session_id,
        state=ResearchFlowState.model_validate(checkpoint_obj.state_payload),
    )
    assert commit_res.committed_count == 1
    assert k_svc.committed == 1
