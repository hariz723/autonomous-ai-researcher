"""Typed CrewAI Flow state schema persisted across checkpoints and HITL gates."""

from typing import Literal

from pydantic import BaseModel, Field

from app.orchestration.schemas import (
    AnalysisSynthesis,
    ConsolidatedEvidenceBundle,
    EvaluationIssue,
    EvaluationScorecard,
    FactCheckReport,
    KnowledgeReconciliationResult,
    ResearchPlan,
    StructuredResearchReport,
)


class ResearchFlowState(BaseModel):
    """Serializable state carried through AutonomousResearchFlow."""

    id: str = ""
    workspace_id: str = ""
    prompt: str = ""
    execution_mode: Literal["autonomous", "supervised"] = "supervised"
    research_depth: Literal["standard", "deep"] = "standard"
    llm_provider_override: Literal["default", "ollama", "groq"] = "default"
    has_private_docs: bool = False
    attached_document_ids: list[str] = Field(default_factory=list)

    # Lifecycle & Loop Counters
    stage: str = "initialized"
    report_version: int = 1
    self_correction_iteration: int = 0
    max_self_correction_iterations: int = 2
    human_revision_iteration: int = 0
    max_human_revision_iterations: int = 2
    score_history: list[float] = Field(default_factory=list)
    previous_issue_keys: list[str] = Field(default_factory=list)
    locked_section_ids: list[str] = Field(default_factory=list)
    active_revision_issues: list[EvaluationIssue] = Field(default_factory=list)
    scorecard_history: list[EvaluationScorecard] = Field(default_factory=list)

    # Structured Artifacts Across Stages
    plan: ResearchPlan | None = None
    evidence_bundle: ConsolidatedEvidenceBundle | None = None
    analysis_synthesis: AnalysisSynthesis | None = None
    knowledge_reconciliation: KnowledgeReconciliationResult | None = None
    draft_report: StructuredResearchReport | None = None
    fact_check: FactCheckReport | None = None
    evaluation: EvaluationScorecard | None = None

    # HITL State
    hitl_gate: Literal["none", "plan_approval", "report_approval"] = "none"
    hitl_decision: Literal["pending", "approved", "rejected"] = "pending"
    hitl_rejection_mode: Literal["none", "request_revision", "terminal_reject"] = "none"
    hitl_feedback: str | None = None
    hitl_reminder_sent: bool = False
    escalation_reason: str | None = None
    error_message: str | None = None
