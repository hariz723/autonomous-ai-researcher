# Layer 07: Self-Correction and Human-in-the-Loop (HITL)

**Layer:** Layer 07 — Self-Correction and Human-in-the-Loop  
**Status:** Draft for Review  
**Last Updated:** 2026-12-14  
**Related Artifacts:** [layer-01-project-foundation.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-01-project-foundation.md), [layer-03-multi-agent-architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-03-multi-agent-architecture.md), [database-schema.md](file:///home/hari/projects/autonomous-ai-researcher/specs/database-schema.md), [layer-05-tools-and-mcp-integration.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-05-tools-and-mcp-integration.md), [layer-06-rag-knowledge-system.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-06-rag-knowledge-system.md), [progress.md](file:///home/hari/projects/autonomous-ai-researcher/progress.md)

> **Implementation Boundary:** This document specifies the autonomous quality-control, targeted self-correction, HITL governance, and escalation architecture. No application code is implemented until approved.

---

## 1. Quality-Control & HITL Architecture Overview

Quality assurance combines **deterministic Python verifiers**, **agentic auditing (`Fact Checker Agent` + `Reviewer Agent`)**, **targeted section-level regeneration**, and **immutable human approval gates**:

```mermaid
flowchart TB
    Draft["Draft StructuredResearchReport (vN)"] --> DetCheck["1. Deterministic Citation & Schema Check (verify_citations)"]
    DetCheck --> FC["2. Fact Checker Agent (Grounding & Contradictions)"]
    FC --> REV["3. Reviewer Agent (Plan Coverage, Completeness, Scorecard)"]
    REV --> Gate{"4. Thresholds Met?"}

    Gate -->|"Yes"| SensitiveGate["Require Human Approval Before Publish / Knowledge Commit"]
    Gate -->|"No"| LoopGuard{"iter < max_iter AND not stagnated?"}

    LoopGuard -->|"No (Cap / Stagnation)"| Escalate["Escalate to HITL (awaiting_approval + Low-Confidence Flag)"]
    LoopGuard -->|"Yes"| Triage["Route Issues by responsible_agent + target_section_id"]

    Triage -->|"Missing Evidence"| ReResearch["Targeted Retrieval (Web / Doc / RAG Agent)"]
    Triage -->|"Analysis Error"| ReAnalyze["Targeted Re-Analysis (Tech / Data Analyst)"]
    Triage -->|"Writing / Citation Formatting"| ReWrite["Partial Section Regeneration Only (Content / Report Gen)"]

    ReResearch --> ReWrite
    ReAnalyze --> ReWrite
    ReWrite --> Merge["Merge Patched Sections + Increment Report Version"]
    Merge --> DetCheck

    SensitiveGate --> Human{"Human Decision (Optimistic Lock)"}
    Escalate --> Human
    Human -->|"Approve"| Publish["Finalize Report + Commit Verified Long-Term Knowledge -> Completed"]
    Human -->|"Reject (Request Revision) & rev < max_rev"| Triage
    Human -->|"Reject (Terminal) OR rev >= max_rev"| TerminalReject["Status: Rejected (Never Published / Never Committed)"]
```

---

## 2. Configurable Quality Thresholds

All thresholds live in `core/config.py` (`Settings` via env vars) with optional workspace/request overrides within safe bounds:

| Env Setting | Default | Bound | Meaning |
| :--- | :--- | :--- | :--- |
| `EVAL_MIN_GROUNDING_SCORE` | `0.80` | `0.50`–`1.00` | Minimum verified citation support ratio across claims |
| `EVAL_MIN_COMPLETENESS_SCORE` | `0.75` | `0.50`–`1.00` | Minimum coverage against `ResearchPlan.sub_questions` |
| `EVAL_MIN_CONSISTENCY_SCORE` | `0.85` | `0.50`–`1.00` | Internal coherence and contradiction-free score |
| `EVAL_MIN_OVERALL_SCORE` | `0.80` | `0.50`–`1.00` | Weighted score: `0.45*grounding + 0.35*completeness + 0.20*consistency` |
| `EVAL_MAX_CONTRADICTED_CLAIMS` | `0` | `0`–`5` | Hard blocker: any unresolved contradiction fails automated QA |
| `EVAL_MAX_UNVERIFIED_CRITICAL` | `0` | `0`–`3` | Hard blocker: zero unverified critical claims allowed |
| `MAX_SELF_CORRECTION_ITERATIONS` | `2` | `0`–`5` | Hard cap on automated revision loops |
| `MAX_HITL_REVISIONS` | `2` | `0`–`5` | Hard cap on human-rejected revision cycles |
| `HITL_APPROVAL_TIMEOUT_HOURS` | `72` | `1`–`720` | Escalation/expiry window for unattended `awaiting_approval` runs |

---

## 3. Reviewer Evaluation Schema (Pydantic v2)

This canonical schema governs `Reviewer Agent` outputs, Python Flow routing, PostgreSQL `evaluation_results` persistence, and the React Findings/Scorecard UI:

```python
IssueType = Literal[
    "missing_citation",
    "unsupported_claim",
    "factual_contradiction",
    "missing_subquestion",
    "incomplete_section",
    "quantitative_mismatch",
    "outdated_source",
]

ResponsibleAgentRole = Literal[
    "web_search_agent",
    "document_analysis_agent",
    "rag_retrieval_agent",
    "technical_analyst_agent",
    "data_analyst_agent",
    "content_generator_agent",
    "report_generator_agent",
]

class EvaluationIssue(BaseModel):
    issue_id: str                                # e.g., "ISS-001"
    issue_type: IssueType
    severity: Literal["critical", "major", "minor"]
    target_section_id: str                       # Exact ReportSection.section_id (e.g., "sec_2_market_size")
    responsible_agent: ResponsibleAgentRole
    claim_or_gap_excerpt: str                    # Exact failing sentence or missing sub-question ID
    actionable_feedback: str                     # Specific instruction for fixing ONLY this issue
    suggested_queries: list[str] = Field(default_factory=list)
    requires_new_evidence: bool = False

class SectionEvaluation(BaseModel):
    section_id: str
    section_title: str
    passed: bool
    grounding_score: float = Field(ge=0.0, le=1.0)
    completeness_score: float = Field(ge=0.0, le=1.0)
    issue_ids: list[str] = Field(default_factory=list)

class EvaluationScorecard(BaseModel):
    iteration_number: int = Field(ge=0)
    grounding_score: float = Field(ge=0.0, le=1.0)
    completeness_score: float = Field(ge=0.0, le=1.0)
    consistency_score: float = Field(ge=0.0, le=1.0)
    overall_score: float = Field(ge=0.0, le=1.0)
    thresholds_applied: dict[str, float | int]
    fact_check_summary: dict[str, int]           # verified, partially_supported, contradicted, unverified_critical
    section_evaluations: list[SectionEvaluation]
    issues: list[EvaluationIssue] = Field(default_factory=list)
    passed: bool
    recommended_action: Literal["pass_to_hitl", "auto_revise", "escalate_to_hitl"]
    escalation_reason: str | None = None
```

### Deterministic Guardrail Over Agent Scores
CrewAI `Task(guardrail=validate_qa_consistency)` enforces in Python that `Reviewer Agent` **cannot** return `passed=True` if:
- `fact_check_summary["contradicted"] > EVAL_MAX_CONTRADICTED_CLAIMS`
- `fact_check_summary["unverified_critical"] > EVAL_MAX_UNVERIFIED_CRITICAL`
- `overall_score < EVAL_MIN_OVERALL_SCORE` or any component score is below its configured minimum
- Any dangling `[C-XXX]` citation tag is detected by `verify_citations`.

---

## 4. Quality Evaluation Checks (5 Pillars)

1. **Citation Validation (Deterministic + Agentic)**:
   - Deterministic `verify_citations` confirms every inline `[C-XXX]` marker exists in `source_citations`, matches an active retrieved chunk/URL, and exhibits lexical/entity grounding with its adjacent claim.
2. **Factual Consistency Checks (`Fact Checker Agent`)**:
   - Detects internal contradictions across sections (e.g., Executive Summary states `15%` growth while Section 3 states `22%`) and external conflicts across sources (uploaded PDF vs. web article). Conflicts must be surfaced explicitly rather than silently averaged.
3. **Missing Information Detection (`Reviewer Agent`)**:
   - Compares `ResearchPlan.sub_questions` against `StructuredResearchReport.sections`. Every `required` sub-question must be answered or accompanied by an explicit evidence-gap note.
4. **Content Completeness Checks (`Reviewer Agent`)**:
   - Ensures all mandatory report structural elements exist (`executive_summary`, `methodology`, thematic `sections`, `citations`, `limitations`), quantitative claims include units/timeframes, and no placeholder/truncated text remains.
5. **Research Quality Scoring**:
   - Computes per-section and aggregate scores stored persistently in `evaluation_results`.

---

## 5. Targeted Automatic Revision & Loop-Prevention Guarantees

### 5.1 Targeted Routing & Partial Section Regeneration
When `scorecard.passed == False` and revision is permitted:
1. **Group Issues**: Python Flow groups `scorecard.issues` by `target_section_id` and `responsible_agent`.
2. **Evidence-Only Sub-Tasks (When `requires_new_evidence=True`)**:
   - Only the flagged specialist agents run targeted tasks using `issue.suggested_queries` and `issue.actionable_feedback`:
     - `web_search_agent` -> targeted `web_search` / `extract_url_content`
     - `rag_retrieval_agent` -> reformulated `search_qdrant_knowledge`
     - `document_analysis_agent` -> targeted `read_pdf_content` page scan
     - `technical_analyst_agent` / `data_analyst_agent` -> targeted re-analysis / Python sandbox check
   - New evidence items append to `ConsolidatedEvidenceBundle` with fresh `[C-XXX]` citation codes.
3. **Selective Section Regeneration**:
   - Sections with `SectionEvaluation.passed == True` are marked **`locked_sections`** and passed read-only.
   - `Content Generator Agent` and `Report Generator Agent` receive **only** `failing_sections`, their specific `EvaluationIssue` feedback, and newly gathered evidence, producing `PartialSectionPatch` objects (`section_id`, `updated_markdown`, `updated_citation_ids`).
   - Python Flow deterministically merges patched sections into `StructuredResearchReport`, increments `report_version`, and runs re-evaluation **only** on patched sections plus global summary consistency.

### 5.2 Infinite Loop Prevention (Hard Guarantees)
1. **Monotonic Iteration Counters in Flow State**: `self_correction_iteration` and `human_revision_iteration` are persisted in PostgreSQL (`research_sessions` + `flow_checkpoints`) and incremented **before** dispatching any revision task.
2. **Zero-LLM Control Over Loop Termination**: CrewAI agents never decide whether to continue looping; `AutonomousResearchFlow.@router` evaluates `self_correction_iteration < max_self_correction_iterations` strictly in Python.
3. **Stagnation / No-Progress Circuit Breaker**:
   - Before starting iteration `k >= 2`, Python Flow compares `scorecard[k-1].overall_score` vs `scorecard[k-2].overall_score` and checks issue overlap.
   - If `delta_score < 0.02` AND the same `critical`/`major` issues persist, the Flow **terminates auto-revision early** and escalates directly to HITL (`escalation_reason = "revision_stagnation"`).

### 5.3 Targeted Revision Sequence Diagram

```mermaid
sequenceDiagram
    participant MF as AutonomousResearchFlow
    participant FC as Fact Checker Agent
    participant REV as Reviewer Agent
    participant SP as Responsible Specialist (e.g. Web / Data Agent)
    participant CG as Content/Report Generator
    participant PG as PostgreSQL

    MF->>FC: Audit Draft Report (v1)
    FC-->>MF: FactCheckReport (ISS-001 in sec_3)
    MF->>REV: Evaluate against ResearchPlan + Thresholds
    REV-->>MF: EvaluationScorecard (passed=false, sec_1=OK, sec_3=FAIL)
    MF->>PG: Persist evaluation_results (iter=1)

    Note over MF: Guard: iter (0) < max (2) AND not stagnated
    MF->>SP: Targeted Task (ONLY ISS-001 queries + feedback)
    SP-->>MF: New Evidence [C-025..C-027]
    MF->>CG: Regenerate ONLY sec_3 (sec_1..sec_2 locked)
    CG-->>MF: PartialSectionPatch (sec_3) -> Report v2
    MF->>FC: Re-verify sec_3 + Executive Summary
    FC-->>MF: FactCheckReport (all verified)
    MF->>REV: Re-score Report v2
    REV-->>MF: EvaluationScorecard (passed=true)
    MF->>PG: Save checkpoint & transition to awaiting_approval
```

---

## 6. Human-in-the-Loop (HITL) Governance & Sensitive Actions

### 6.1 Actions Strictly Requiring Human Approval
The platform enforces a hard architectural rule: **agents cannot self-approve sensitive or irreversible actions**:
1. **Publishing / Finalizing Reports**: Transitioning `research_reports.approval_status` to `'approved'` and `research_sessions.status` to `'completed'`.
2. **Committing Long-Term Knowledge**: Writing `CandidateKnowledgeClaim` entries into Qdrant `knowledge_entries` and PostgreSQL (`KnowledgeService.commit_verified_knowledge()`).
3. **Plan Sign-Off (Supervised Mode)**: Approving `ResearchPlan` before external searches or deep multi-agent execution begins (`execution_mode = "supervised"`).
4. **Sensitive External Actions (Future/MCP Policy)**: Any MCP tool tagged `requires_hitl=True` (e.g., outbound webhooks, external ticket/email creation, external write APIs) pauses the Flow before execution for explicit human sign-off.

### 6.2 Approval & Rejection Workflows

#### A. Approval Workflow
1. Reviewer inspects Findings, Citations (`[C-XXX]`), `EvaluationScorecard`, and any escalation banners in the React HITL Console.
2. Reviewer submits `POST /api/v1/runs/{session_id}/decision`:
   ```json
   {
     "gate_type": "report_approval",
     "decision": "approved",
     "feedback": "Verified Q3 figures against attached PDF.",
     "expected_version": 3
   }
   ```
3. FastAPI checks RBAC (`reviewer` / `admin`, or `researcher` only if `ALLOW_SELF_APPROVAL=true`), executes an optimistic-lock update (`WHERE status = 'awaiting_approval' AND version = :expected_version`), inserts an immutable `approval_history` row, and enqueues `resume_run`.
4. Worker finalizes the report, commits eligible verified claims to Long-Term Knowledge, and marks the session `completed`.

#### B. Rejection Workflow
Reviewer submits `decision = "rejected"` with a required `rejection_mode` and mandatory `feedback`:
1. **`rejection_mode = "request_revision"`** *(if `human_revision_count < MAX_HITL_REVISIONS`)*:
   - Records `approval_history` (`decision = "rejected"`), increments `human_revision_count`, converts reviewer `feedback` into a high-priority `EvaluationIssue(severity="critical", ...)` targeting the specified section(s) (or full review triage), and re-queues targeted revision.
2. **`rejection_mode = "terminal_reject"`** *(or `human_revision_count >= MAX_HITL_REVISIONS`)*:
   - Records `approval_history`, marks `research_reports.approval_status = "rejected"` and `research_sessions.status = "rejected"`.
   - Zero claims are committed to Long-Term Knowledge; report remains viewable in history strictly labeled `REJECTED`.

---

## 7. Failure and Escalation Workflows

| Failure / Trigger Condition | Detection Point | Escalation / Recovery Behavior |
| :--- | :--- | :--- |
| **Auto-Correction Cap Exhausted** (`iter == max_self_correction_iterations`) | Flow `@router(run_quality_assurance)` | Do **not** fail silently or loop again. Transition to `awaiting_approval` with `escalation_reason = "max_self_correction_reached"`, highlighting remaining `EvaluationIssue` warnings so the human decides whether to accept with caveats, steer manually, or reject. |
| **Revision Stagnation** (`delta < 0.02` & recurring issues) | Flow `@router(run_quality_assurance)` | Stop auto-correction early and escalate to `awaiting_approval` (`escalation_reason = "revision_stagnation"`). |
| **Human Revision Cap Exhausted** (`human_rev == max_hitl_revisions`) | FastAPI HITL endpoint / Flow resume | Reject further revision requests (`409 Conflict` for `request_revision`), allowing only `terminal_reject` or `approved` (with explicit notes). |
| **HITL Approval Timeout** (`> HITL_APPROVAL_TIMEOUT_HOURS`) | Periodic Watchdog job | Emit reminder notification at 50% window; if configured `HITL_AUTO_EXPIRE=true`, transition `awaiting_approval -> cancelled` (`expired`) cleanly without losing draft artifacts. |
| **Evaluator / LLM Malformed Output** | Task `guardrail` + `max_retry_limit` | Trigger schema-repair retry (`ADR-005`). If still malformed after retries, preserve checkpoint, mark `status = "failed"` (`error_code = "QA_EVALUATOR_FAILED"`), and surface `Retry from Checkpoint` action in UI. |
| **Unrecoverable Tool / Ollama Outage** | Worker job handler | Checkpoint last completed stage in PostgreSQL `flow_checkpoints`, transition `status = "failed"`, emit `run_failed` SSE event, and allow safe resume once dependency recovers. |

---

## 8. Immutable Audit History

Every quality check, revision, and human decision leaves a permanent, append-only trail in PostgreSQL:
1. **`evaluation_results`**: Stores every iteration's scores, threshold snapshot, fact-check breakdown, and `revision_instructions`.
2. **`research_reports`**: Versioned (`report_version = 1, 2, ...`) so reviewers can diff draft v1 vs. revised v2.
3. **`approval_history`**: Append-only audit table (`session_id`, `report_id`, `reviewer_id`, `gate_type`, `decision`, `feedback`, `decided_at`)—rows are never updated or deleted.
4. **`run_events` & Langfuse Traces**: Correlated timeline of `qa_failed`, `targeted_revision_started`, `escalation_triggered`, `hitl_approved`, and `hitl_rejected` events.
