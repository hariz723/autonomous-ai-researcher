"""Pydantic v2 DTOs for research runs, SSE events, timeline, and HITL decisions."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.orchestration.schemas import ResearchPlan

ExecutionMode = Literal["autonomous", "supervised"]
ResearchDepth = Literal["standard", "deep"]
LLMProviderOverride = Literal["default", "ollama", "groq"]


class CreateResearchRunRequest(BaseModel):
    """Payload to enqueue a new autonomous or supervised research run."""

    title: str = Field(min_length=3, max_length=255)
    prompt: str = Field(min_length=10, max_length=12000)
    execution_mode: ExecutionMode = "supervised"
    research_depth: ResearchDepth = "standard"
    attached_document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    allow_external_search: bool = True
    allow_workspace_rag_fallback: bool = True
    llm_provider: LLMProviderOverride = "default"


class ResearchSessionSummary(BaseModel):
    """Summary representation of a research session."""

    model_config = ConfigDict(from_attributes=True)

    session_id: uuid.UUID
    request_id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    execution_mode: ExecutionMode
    research_depth: ResearchDepth
    status: str
    current_stage: str
    attempt_number: int
    self_correction_count: int
    human_revision_count: int
    version: int
    error_summary: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class PaginatedRunsResponse(BaseModel):
    """Paginated list envelope for research runs."""

    items: list[ResearchSessionSummary]
    total: int
    page: int
    page_size: int
    has_next: bool


class EvaluationSummary(BaseModel):
    """Persisted QA scorecard iteration summary."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    iteration_number: int
    grounding_score: float
    completeness_score: float
    consistency_score: float
    overall_score: float
    passed: bool
    fact_check_summary: dict[str, Any]
    revision_instructions: str | None = None
    evaluated_at: datetime


class CitationSummary(BaseModel):
    """Source citation provenance entry linked to a session."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    citation_code: str
    source_type: str
    document_id: uuid.UUID | None = None
    knowledge_id: uuid.UUID | None = None
    external_url: str | None = None
    title: str
    excerpt: str
    location_meta: dict[str, Any]
    retrieved_at: datetime


class ApprovalSummary(BaseModel):
    """Immutable HITL decision audit record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    report_id: uuid.UUID | None = None
    reviewer_id: uuid.UUID
    gate_type: str
    decision: str
    feedback: str | None = None
    decided_at: datetime


class RunEventResponse(BaseModel):
    """Ordered lifecycle event returned in run details, timeline, and SSE."""

    model_config = ConfigDict(from_attributes=True)

    seq: int
    event_type: str
    payload_json: dict[str, Any]
    created_at: datetime


class ReportSummaryRef(BaseModel):
    """Latest report version snapshot embedded in ResearchSessionDetail."""

    id: uuid.UUID
    report_version: int
    title: str
    executive_summary: str
    approval_status: str
    version: int
    created_at: datetime


class ResearchSessionDetail(ResearchSessionSummary):
    """Full research session snapshot for polling fallback and HITL review."""

    prompt: str
    research_plan_json: dict[str, Any] | None = None
    hitl_gate: str = "none"
    escalation_reason: str | None = None
    evaluations: list[EvaluationSummary] = Field(default_factory=list)
    latest_report: ReportSummaryRef | None = None
    citations: list[CitationSummary] = Field(default_factory=list)
    approvals: list[ApprovalSummary] = Field(default_factory=list)
    latest_events: list[RunEventResponse] = Field(default_factory=list)


class AgentExecutionResponse(BaseModel):
    """Per-agent execution telemetry row."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    crew_name: str
    agent_name: str
    llm_model: str
    status: str
    iteration_count: int
    duration_ms: int | None = None
    token_usage_json: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None = None


class TaskExecutionResponse(BaseModel):
    """Per-task execution telemetry row."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_execution_id: uuid.UUID
    task_name: str
    status: str
    retry_count: int
    tool_calls_json: list[dict[str, Any]]
    output_summary_json: dict[str, Any]
    error_message: str | None = None
    started_at: datetime
    finished_at: datetime | None = None


class ExecutionTimelineResponse(BaseModel):
    """Full agent, task, and event execution timeline for a session."""

    session_id: uuid.UUID
    agent_executions: list[AgentExecutionResponse]
    task_executions: list[TaskExecutionResponse]
    run_events: list[RunEventResponse]


class HITLDecisionRequest(BaseModel):
    """API request payload for POST /api/v1/runs/{session_id}/decision."""

    gate_type: Literal["plan_approval", "report_approval"]
    decision: Literal["approved", "rejected"]
    rejection_mode: Literal["request_revision", "terminal_reject"] | None = None
    feedback: str | None = Field(default=None, max_length=4000)
    edited_plan: ResearchPlan | None = None
    target_section_id: str | None = Field(default=None, max_length=128)
    expected_version: int = Field(ge=1)
