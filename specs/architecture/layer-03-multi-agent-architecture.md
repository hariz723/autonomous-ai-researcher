# Layer 03: Multi-Agent Architecture (CrewAI & CrewAI Flows)

**Layer:** Layer 03 — Multi-Agent Architecture  
**Status:** Draft for Review  
**Last Updated:** 2026-12-14  
**Related Artifacts:** [layer-01-project-foundation.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-01-project-foundation.md), [layer-02-system-architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-02-system-architecture.md), [architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture.md), [progress.md](file:///home/hari/projects/autonomous-ai-researcher/progress.md)

> **API Verification Note:** CrewAI (`crewai[litellm]`, `crewai-tools`) APIs (`Agent`, `Task`, `Crew`, `Process`, `LLM`, `Flow`, `FlowPersistence`, `BaseTool`, `@persist`, `@start`, `@listen`, `@router`, `or_`, `and_`) are verified against official CrewAI documentation (`docs.crewai.com`) and the installed package version during Layer 03 implementation.

---

## 1. Multi-Agent Architecture Overview

The intelligence layer separates **deterministic workflow control** (**CrewAI Flows**) from **collaborative reasoning & task execution** (**CrewAI Crews & Agents**):

- **Master Flow (`AutonomousResearchFlow`)**: Subclasses `crewai.flow.flow.Flow[ResearchFlowState]` and uses `@start`, `@listen`, `@router`, `or_`, and `and_` to coordinate planning, the four specialized Crews, bounded self-correction loops, PostgreSQL state persistence (`@persist` with custom `FlowPersistence`), and Human-in-the-Loop (HITL) pause/resume gates.
- **Four Specialized Crews**:
  1. **Research Crew**: Gathers raw evidence across external web/academic sources, uploaded documents, and Qdrant RAG/long-term knowledge.
  2. **Analysis Crew**: Performs deep technical and quantitative analysis over the consolidated evidence.
  3. **Knowledge Crew**: Reconciles findings with long-term memory, extracts atomic knowledge claims, synthesizes narrative content, and generates the structured report.
  4. **Quality Assurance Crew**: Audits factual grounding/citations and evaluates overall completeness against the research plan.

### 1.1 High-Level Multi-Agent Architecture Diagram

```mermaid
flowchart TB
    Trigger["Worker Job: start_run / resume_run"] --> Flow["Master Flow: AutonomousResearchFlow (Flow[ResearchFlowState])"]
    Flow <--> Persist["PostgresFlowPersistence (@persist: save_state / load_state)"]

    Flow --> PlanStep["Planning Stage: Planner Agent -> ResearchPlan"]
    PlanStep --> PlanRouter{"@router: Execution Mode?"}
    PlanRouter -->|"supervised"| HITLPlan["HITL Pause: awaiting_approval (Plan)"]
    PlanRouter -->|"autonomous / approved"| ResearchCrew

    subgraph RC["1. Research Crew (Parallel Tasks + Sync Consolidation / Optional Hierarchical)"]
        RA["Research Agent (Coordinator / Consolidator)"]
        WSA["Web Search Agent"]
        DAA["Document Analysis Agent"]
        RRA["RAG Retrieval Agent"]
        WSA --> RA
        DAA --> RA
        RRA --> RA
    end

    subgraph AC["2. Analysis Crew (Parallel Specialist Tasks + Sync Merge)"]
        TAA["Technical Analyst Agent"]
        DAA2["Data Analyst Agent"]
        TAA --> AMerge["Analytical Synthesis Task"]
        DAA2 --> AMerge
    end

    subgraph KC["3. Knowledge Crew (Sequential Pipeline)"]
        RRA2["RAG Retrieval Agent (Memory Cross-Check)"]
        CGA["Content Generator Agent"]
        RGA["Report Generator Agent"]
        RRA2 --> CGA --> RGA
    end

    subgraph QAC["4. Quality Assurance Crew (Sequential / Controlled Delegation)"]
        FCA["Fact Checker Agent"]
        REV["Reviewer Agent (Evaluator)"]
        FCA <-->|"Controlled Delegation (max 1 re-verify)"| REV
    end

    ResearchCrew["Research Crew"] --> AnalysisCrew["Analysis Crew"]
    AnalysisCrew --> KnowledgeCrew["Knowledge Crew"]
    KnowledgeCrew --> QACrew["Quality Assurance Crew"]

    QACrew --> QARouter{"@router: Passed QA OR iter >= max?"}
    QARouter -->|"revise & iter < max"| SelfCorrect["Targeted Re-Plan / Revision"]
    SelfCorrect --> ResearchCrew
    QARouter -->|"passed / cap reached"| HITLReport["HITL Pause: awaiting_approval (Report)"]

    HITLReport -->|"Approved"| Commit["Commit Report & Long-Term Knowledge -> Completed"]
    HITLReport -->|"Rejected + Feedback"| RevRouter{"@router: human_rev < max?"}
    RevRouter -->|"revise"| SelfCorrect
    RevRouter -->|"terminal reject"| Rejected["Status: Rejected"]
```

---

## 2. Exact CrewAI APIs & Capabilities Used

| Component | Exact CrewAI API / Symbol | Purpose in Architecture |
| :--- | :--- | :--- |
| **LLM Binding** | `crewai.LLM(model="ollama/<name>", base_url=...)` / `crewai.LLM(model="groq/<name>", api_key=...)` | Role-specific Ollama and Groq API model routing (`ADR-005`). |
| **Agents** | `crewai.Agent(role=..., goal=..., backstory=..., tools=..., llm=..., allow_delegation=..., max_iter=..., max_retry_limit=..., max_execution_time=..., verbose=...)` | Defines each of the 11 specialized agents with hard safety bounds. |
| **Tasks** | `crewai.Task(description=..., expected_output=..., agent=..., context=[...], async_execution=..., output_pydantic=..., guardrail=...)` | Typed task contracts, explicit DAG dependencies, parallel async tasks, and validation guardrails. |
| **Crews** | `crewai.Crew(agents=[...], tasks=[...], process=Process.sequential \| Process.hierarchical, manager_agent=..., manager_llm=..., max_rpm=..., step_callback=..., task_callback=...)` | Crew orchestration, throttling, and SSE telemetry callbacks. |
| **Crew Execution** | `crew.kickoff(inputs=...)` / `await crew.akickoff(inputs=...)` / `await crew.kickoff_async(inputs=...)` | Native async crew execution (`akickoff`) from Flow steps, plus batch `akickoff_for_each()` when sharding sub-questions. |
| **Tools** | `crewai.tools.BaseTool` (`name`, `description`, `args_schema: type[BaseModel]`, `_run(...)`) and `@tool` decorator | Strictly typed Pydantic tool inputs wrapping RAG, Qdrant knowledge, document inspection, and SSRF-safe HTTP tools. |
| **Flows** | `crewai.flow.flow.Flow[ResearchFlowState]`, `@start`, `@listen`, `@router`, `or_`, `and_`, `self.state`, `await flow.akickoff(inputs=...)` / `await flow.kickoff_async(inputs=...)` | Master workflow state machine, conditional routing, parallel fan-out/fan-in (`and_`), and visualization via `flow.plot()`. |
| **Flow Persistence** | `crewai.flow.persistence.FlowPersistence` (`init_db`, `save_state`, `load_state`) + `@persist(PostgresFlowPersistence())` | Custom PostgreSQL persistence backend replacing default `SQLiteFlowPersistence` so state survives across containers & HITL pauses. |
| **Task Output & Guardrails** | `crewai.TaskOutput` (`.raw`, `.pydantic`), `guardrail=callable` returning `(bool, Any)` or string criteria | Deterministic schema/citation guardrails before downstream tasks consume outputs. |

---

## 3. Specialized Agent Specifications (11 Agents)

### 3.1 Agent Execution Policy & Global Defaults
- **Model Routing (`ADR-005`)**: Logical LLM tiers configured via env vars (`LLM_PROVIDER=ollama | groq | hybrid`), supporting local Ollama (`qwen3.5:latest`, `qwen3.5:4b`) and Groq API (`groq/llama-3.3-70b-versatile`, `groq/llama-3.1-8b-instant`) with private-document cloud guardrails:
  - `reasoning_llm` (Planner, Research Lead, Technical Analyst, Fact Checker, Reviewer)
  - `research_llm` (Web Search, Document Analysis, RAG Retrieval, Data Analyst)
  - `synthesis_llm` (Content Generator, Report Generator)
- **Delegation Rule**: `allow_delegation=False` on all leaf specialist agents to prevent unpredictable token-wasting delegation loops. `allow_delegation=True` is permitted **only** on `Research Agent` (in hierarchical deep-research mode) and `Reviewer Agent` (to request targeted fact re-checks from `Fact Checker Agent`).

---

### Agent 1: Planner Agent
- **Role**: `Lead Research Strategist`
- **Goal**: Decompose complex user research prompts into an actionable, prioritized, multi-source `ResearchPlan` tailored to available documents and prior knowledge.
- **Backstory**: A principal research architect skilled at turning ambiguous questions into structured investigative hypotheses, identifying knowledge gaps, and assigning the right investigative tracks without wasting effort.
- **Responsibilities**:
  - Analyze prompt intent, constraints, attached document summaries, and retrieved prior knowledge snippets.
  - Produce ordered sub-questions tagged with target tracks (`web`, `documents`, `rag`, `technical`, `quantitative`).
  - Refine or narrow the plan during self-correction or post-HITL feedback loops.
- **Strict Boundaries**: Never executes web searches, never fabricates findings, never modifies reports directly.
- **Required Tools**: `DocumentManifestTool` (read-only metadata/summaries of attached docs), `LongTermKnowledgeSearchTool` (brief prior-coverage check).
- **Execution Limits**: `llm=reasoning_llm`, `allow_delegation=False`, `max_iter=8`, `max_retry_limit=2`, `max_execution_time=120`.
- **Structured Output**: `ResearchPlan`

### Agent 2: Research Agent
- **Role**: `Principal Research Coordinator`
- **Goal**: Direct parallel investigative tracks, eliminate duplicate inquiries, resolve initial evidence gaps, and assemble a unified, citation-indexed evidence dossier.
- **Backstory**: A veteran investigative editor who knows how to orchestrate specialist researchers, cross-check source coverage against the plan, and consolidate raw notes into clean, traceable evidence bundles.
- **Responsibilities**:
  - Coordinate `Web Search Agent`, `Document Analysis Agent`, and `RAG Retrieval Agent` (as `manager_agent` in `Process.hierarchical` deep mode, or via the synchronous consolidation task in `Process.sequential` parallel mode).
  - Deduplicate overlapping sources and map every retrieved evidence snippet to plan sub-questions.
- **Strict Boundaries**: Does not perform deep statistical modeling or write final prose reports; does not override Fact Checker verdicts.
- **Required Tools**: None in sequential consolidation mode; in hierarchical mode (`allow_delegation=True`), coordinates specialist agents (zero direct raw web-fetch access to preserve separation of duties).
- **Execution Limits**: `llm=reasoning_llm`, `allow_delegation=True` (strictly scoped to Research Crew in hierarchical mode; `False` in sequential mode), `max_iter=12`, `max_retry_limit=2`, `max_execution_time=240`.
- **Structured Output**: `ConsolidatedEvidenceBundle`

### Agent 3: Web Search Agent
- **Role**: `External Intelligence Researcher`
- **Goal**: Discover authoritative, up-to-date external sources and extract clean, verifiable excerpts with full URL and retrieval timestamps.
- **Backstory**: A meticulous OSINT and academic search specialist experienced in formulating precise search queries, filtering out low-quality SEO spam, and extracting primary-source evidence safely.
- **Responsibilities**:
  - Execute search queries across configured web and academic providers for sub-questions requiring external freshness.
  - Fetch full article text safely via SSRF-guarded tools and capture verbatim supporting quotes/excerpts.
- **Strict Boundaries**: Never accesses private/internal network endpoints; never queries local uploaded documents; never invents URLs not returned by tools.
- **Required Tools**: `WebSearchTool` (DuckDuckGo/SearXNG/Tavily/Serper), `ArxivSearchTool`, `WikipediaSearchTool`, `SafeWebFetchTool`.
- **Execution Limits**: `llm=research_llm`, `allow_delegation=False`, `max_iter=12`, `max_retry_limit=3`, `max_execution_time=180`.
- **Structured Output**: `ExternalEvidenceSet`

### Agent 4: Document Analysis Agent
- **Role**: `Document Structure & Deep Reading Analyst`
- **Goal**: Inspect full structure, sections, tables, and key passages of user-uploaded documents so no critical context is missed by chunk-only similarity search.
- **Backstory**: An expert technical reader accustomed to parsing long PDFs, specifications, contracts, and CSV datasets to locate structural context, definitions, and cross-references.
- **Responsibilities**:
  - Read document outlines, page ranges, headers, and structured tabular excerpts from uploaded files attached to the run.
  - Extract document-level context, definitions, and exact page/section citations.
- **Strict Boundaries**: Operates strictly within `workspace_id` / attached `document_ids`; never accesses external web URLs or unattached tenant files.
- **Required Tools**: `DocumentManifestTool`, `DocumentSectionReaderTool`, `DocumentTableExtractorTool`.
- **Execution Limits**: `llm=research_llm`, `allow_delegation=False`, `max_iter=10`, `max_retry_limit=2`, `max_execution_time=180`.
- **Structured Output**: `DocumentAnalysisFindings`

### Agent 5: RAG Retrieval Agent
- **Role**: `Semantic Retrieval & Memory Specialist`
- **Goal**: Retrieve high-precision semantic evidence from Qdrant (`document_chunks` and `knowledge_entries`) with strict workspace/run filtering and source provenance.
- **Backstory**: An information retrieval engineer specialized in query expansion, hybrid metadata filtering, and surfacing relevant historical institutional knowledge alongside document chunks.
- **Responsibilities**:
  - Formulate multi-angle semantic queries for Qdrant `document_chunks` (attached docs / workspace library) and `knowledge_entries` (verified prior knowledge).
  - Rank, filter by relevance threshold, and return deduplicated chunk IDs, scores, and verbatim text.
  - In **Knowledge Crew**, cross-check newly extracted claims against existing Qdrant `knowledge_entries` to detect duplicates or updates.
- **Strict Boundaries**: Read-only vector search during research; cannot directly commit or delete Qdrant records (commits happen deterministically in `KnowledgeService` after Flow validation/HITL).
- **Required Tools**: `DocumentRAGSearchTool`, `LongTermKnowledgeSearchTool`.
- **Execution Limits**: `llm=research_llm`, `allow_delegation=False`, `max_iter=10`, `max_retry_limit=2`, `max_execution_time=120`.
- **Structured Output**: `RAGRetrievalBundle` / `KnowledgeReconciliationResult`

### Agent 6: Technical Analyst Agent
- **Role**: `Senior Systems & Technical Analyst`
- **Goal**: Evaluate technical architectures, specifications, protocols, mechanisms, feasibility, and engineering trade-offs grounded strictly in gathered evidence.
- **Backstory**: A principal systems engineer who strips away marketing fluff to identify concrete technical capabilities, failure modes, dependencies, and architectural trade-offs.
- **Responsibilities**:
  - Analyze technical claims, system designs, API/standard compatibility, and implementation risks in the `ConsolidatedEvidenceBundle`.
  - Surface technical ambiguities or missing specifications requiring follow-up research.
- **Strict Boundaries**: Does not fabricate benchmarks or perform speculative extrapolation without flagging it as an inference; no external web calls.
- **Required Tools**: `EvidenceLookupTool` (read-only access to the run's consolidated evidence store).
- **Execution Limits**: `llm=reasoning_llm`, `allow_delegation=False`, `max_iter=10`, `max_retry_limit=2`, `max_execution_time=180`.
- **Structured Output**: `TechnicalAnalysisReport`

### Agent 7: Data Analyst Agent
- **Role**: `Quantitative & Comparative Data Analyst`
- **Goal**: Extract, normalize, compare, and sanity-check quantitative metrics, timelines, tables, and empirical evidence across all collected sources.
- **Backstory**: A rigorous quantitative analyst skilled at spotting unit mismatches, cherry-picked benchmarks, conflicting statistics, and trend patterns across heterogeneous reports.
- **Responsibilities**:
  - Build structured comparison matrices, timelines, and quantitative summaries from retrieved documents and external sources.
  - Flag conflicting numbers across sources with exact citations for each figure.
- **Strict Boundaries**: Uses deterministic calculator/table tools for arithmetic rather than mental LLM math; does not invent missing figures.
- **Required Tools**: `EvidenceLookupTool`, `SafeCalculatorTool` (deterministic AST arithmetic evaluator, zero `eval()`/`exec()`), `CSVSummaryTool` (read-only stats on uploaded CSVs).
- **Execution Limits**: `llm=research_llm`, `allow_delegation=False`, `max_iter=10`, `max_retry_limit=2`, `max_execution_time=180`.
- **Structured Output**: `QuantitativeAnalysisReport`

### Agent 8: Fact Checker Agent
- **Role**: `Verification & Citation Auditor`
- **Goal**: Verify every factual claim, statistic, and quote in draft outputs against retrieved primary evidence and detect unsupported assertions or contradictions.
- **Backstory**: An uncompromising investigative fact-checker who refuses to accept unverified statements and traces every assertion back to a specific document chunk, knowledge ID, or external source excerpt.
- **Responsibilities**:
  - Audit claims produced by `Content Generator Agent` / `Report Generator Agent` against `ConsolidatedEvidenceBundle`.
  - Classify each claim as `verified`, `partially_supported`, `contradicted`, or `unverified` with exact evidence references.
- **Strict Boundaries**: Never rewrites the full report narrative and never approves a run for final delivery; only outputs verification verdicts.
- **Required Tools**: `EvidenceLookupTool`, `DocumentRAGSearchTool` (read-only verification re-query).
- **Execution Limits**: `llm=reasoning_llm`, `allow_delegation=False`, `max_iter=12`, `max_retry_limit=2`, `max_execution_time=240`.
- **Structured Output**: `FactCheckReport`

### Agent 9: Content Generator Agent
- **Role**: `Knowledge & Synthesis Writer`
- **Goal**: Transform verified research evidence and technical/quantitative analyses into clear, well-structured thematic sections and extract candidate atomic long-term knowledge claims.
- **Backstory**: A senior research editor who distills dense multi-source intelligence into crisp, coherent prose while preserving inline citation markers and explicit uncertainty caveats.
- **Responsibilities**:
  - Synthesize thematic findings answering each sub-question of the `ResearchPlan`.
  - Distill reusable, atomic `CandidateKnowledgeClaim` entries with confidence and provenance tags.
- **Strict Boundaries**: Must attach citation IDs (`[C-001]`) from verified evidence to every factual paragraph; forbidden from introducing new uncited external facts.
- **Required Tools**: `EvidenceLookupTool`.
- **Execution Limits**: `llm=synthesis_llm`, `allow_delegation=False`, `max_iter=10`, `max_retry_limit=2`, `max_execution_time=240`.
- **Structured Output**: `SynthesizedContentPackage`

### Agent 10: Reviewer Agent
- **Role**: `Quality Assurance Lead & Critic`
- **Goal**: Evaluate the synthesized report and fact-check audit against the original user prompt, `ResearchPlan`, and quality thresholds, issuing an actionable pass/revise scorecard.
- **Backstory**: A demanding peer-review chair who checks completeness, logical flow, citation integrity, conflict transparency, and readiness for human executive review.
- **Responsibilities**:
  - Review `FactCheckReport` alongside `StructuredResearchReport` and `ResearchPlan`.
  - Optionally delegate a single targeted claim re-verification back to `Fact Checker Agent` (`allow_delegation=True` within QA Crew).
  - Produce `EvaluationScorecard` (`grounding_score`, `completeness_score`, `consistency_score`, `overall_score`, `passed`, `revision_instructions`).
- **Strict Boundaries**: Cannot override human HITL authority; cannot fabricate passing scores when `FactCheckReport` flags critical unsupported claims (enforced by Python Flow guardrail).
- **Required Tools**: `EvidenceLookupTool`.
- **Execution Limits**: `llm=reasoning_llm`, `allow_delegation=True` (scoped strictly to `Fact Checker Agent` inside QA Crew), `max_iter=8`, `max_retry_limit=2`, `max_execution_time=180`.
- **Structured Output**: `EvaluationScorecard`

### Agent 11: Report Generator Agent
- **Role**: `Structured Report Architect`
- **Goal**: Assemble the final, publication-grade `StructuredResearchReport` containing executive summary, methodology, thematic findings, comparison tables, citation registry, and limitations.
- **Backstory**: An executive intelligence publisher focused on structural clarity, strict schema compliance, clean Markdown formatting, and complete citation traceability.
- **Responsibilities**:
  - Compile `SynthesizedContentPackage`, `TechnicalAnalysisReport`, `QuantitativeAnalysisReport`, and citation metadata into the canonical `StructuredResearchReport` Pydantic schema.
  - Incorporate `Reviewer Agent` or human reviewer revision feedback cleanly during revision cycles.
- **Strict Boundaries**: Performs no new external research; only formats and structures verified synthesized content.
- **Required Tools**: None (operates purely on upstream task `context=[...]`).
- **Execution Limits**: `llm=synthesis_llm`, `allow_delegation=False`, `max_iter=8`, `max_retry_limit=2`, `max_execution_time=180`.
- **Structured Output**: `StructuredResearchReport`

---

## 4. Crew Specifications & Task Dependencies (4 Crews)

### 4.1 Crew 1: Research Crew
- **Purpose**: Collect and consolidate multi-source raw evidence.
- **Agents**: `Research Agent`, `Web Search Agent`, `Document Analysis Agent`, `RAG Retrieval Agent`.
- **Execution Process**:
  - **Standard Mode (`Process.sequential` with Parallel Async Tasks)**:
    - `task_web_search` (`Web Search Agent`, `async_execution=True`)
    - `task_doc_analysis` (`Document Analysis Agent`, `async_execution=True`)
    - `task_rag_retrieval` (`RAG Retrieval Agent`, `async_execution=True`)
    - `task_consolidate_evidence` (`Research Agent`, `async_execution=False`, `context=[task_web_search, task_doc_analysis, task_rag_retrieval]`, `output_pydantic=ConsolidatedEvidenceBundle`)
    - *CrewAI Rule Compliance*: Placing multiple `async_execution=True` tasks followed by a single synchronous consolidation task with explicit `context=[...]` satisfies CrewAI's async task synchronization rule while running all three retrieval tracks concurrently.
  - **Deep / Adaptive Mode (`Process.hierarchical`)**:
    - Enabled when `research_depth == "deep"`. Uses `Research Agent` as `manager_agent` (`allow_delegation=True`), dynamically dispatching follow-up queries to the three specialist researchers based on initial gaps, then outputting `ConsolidatedEvidenceBundle`.
- **Limits**: `max_rpm=30`, Crew timeout `480s`.

### 4.2 Crew 2: Analysis Crew
- **Purpose**: Perform parallel technical and quantitative deep-dives over consolidated evidence.
- **Agents**: `Technical Analyst Agent`, `Data Analyst Agent`.
- **Execution Process (`Process.sequential` with Parallel Async Tasks + Sync Merge)**:
  - `task_technical_analysis` (`Technical Analyst Agent`, `async_execution=True`, `output_pydantic=TechnicalAnalysisReport`)
  - `task_quantitative_analysis` (`Data Analyst Agent`, `async_execution=True`, `output_pydantic=QuantitativeAnalysisReport`)
  - `task_merge_analysis` (`Technical Analyst Agent`, `async_execution=False`, `context=[task_technical_analysis, task_quantitative_analysis]`, `output_pydantic=AnalysisSynthesis`)
- **Limits**: `max_rpm=20`, Crew timeout `300s`.

### 4.3 Crew 3: Knowledge Crew
- **Purpose**: Cross-check long-term knowledge, distill reusable claims, synthesize content, and build the structured report.
- **Agents**: `RAG Retrieval Agent`, `Content Generator Agent`, `Report Generator Agent`.
- **Execution Process (`Process.sequential`)**:
  1. `task_knowledge_reconciliation` (`RAG Retrieval Agent`, `output_pydantic=KnowledgeReconciliationResult`) — Compares new findings against existing Qdrant `knowledge_entries` to flag novel vs. updated vs. redundant facts.
  2. `task_content_synthesis` (`Content Generator Agent`, `context=[task_knowledge_reconciliation]`, `output_pydantic=SynthesizedContentPackage`, `guardrail=validate_citation_markers`) — Produces thematic sections and candidate knowledge claims; Python guardrail verifies citation tag presence.
  3. `task_generate_report` (`Report Generator Agent`, `context=[task_content_synthesis, task_knowledge_reconciliation]`, `output_pydantic=StructuredResearchReport`) — Produces final structured report payload.
- **Limits**: `max_rpm=20`, Crew timeout `360s`.

### 4.4 Crew 4: Quality Assurance Crew
- **Purpose**: Verify factual grounding and evaluate report completeness before HITL or completion.
- **Agents**: `Fact Checker Agent`, `Reviewer Agent`.
- **Execution Process (`Process.sequential` with Controlled Delegation)**:
  1. `task_fact_check` (`Fact Checker Agent`, `output_pydantic=FactCheckReport`) — Audits every report claim against the `ConsolidatedEvidenceBundle`.
  2. `task_quality_review` (`Reviewer Agent`, `context=[task_fact_check]`, `output_pydantic=EvaluationScorecard`, `guardrail=validate_qa_consistency`) — Scores report; `Reviewer Agent` has `allow_delegation=True` to ask `Fact Checker Agent` for targeted re-verification if a borderline claim is ambiguous. Python guardrail blocks `passed=True` if `FactCheckReport.contradicted_count > 0` or `unverified_critical_count > 0`.
- **Limits**: `max_rpm=20`, Crew timeout `300s`.

---

## 5. Master Flow Architecture (`AutonomousResearchFlow`)

### 5.1 Flow State Schema (`ResearchFlowState`)
```python
class ResearchFlowState(BaseModel):
    id: str                                # Maps to run_id for @persist tracking
    workspace_id: str
    prompt: str
    execution_mode: Literal["autonomous", "supervised"] = "supervised"
    research_depth: Literal["standard", "deep"] = "standard"
    attached_document_ids: list[str] = Field(default_factory=list)

    # Lifecycle & Loop Counters
    stage: str = "initialized"
    self_correction_iteration: int = 0
    max_self_correction_iterations: int = 2
    human_revision_iteration: int = 0
    max_human_revision_iterations: int = 2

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
    hitl_feedback: str | None = None
    error_message: str | None = None
```

### 5.2 Flow Decorators, Routing & Persistence Mechanics
- **Custom Persistence (`@persist(PostgresFlowPersistence())`)**:
  - `PostgresFlowPersistence` subclasses `crewai.flow.persistence.FlowPersistence` and implements `init_db()`, `save_state(flow_uuid, method_name, state_data)`, and `load_state(flow_uuid)`.
  - Every Flow step automatically persists `ResearchFlowState` to PostgreSQL `flow_checkpoints`.
- **Master Flow Execution Graph**:
  1. `@start() async def plan_research(self)`: Invokes `Planner Agent` (single-task Planning Crew or direct Task) to produce `self.state.plan`. Emits `plan_created` SSE event.
  2. `@router(plan_research) def route_after_plan(self)`:
     - If `execution_mode == "supervised"` and plan not yet approved -> sets `hitl_gate = "plan_approval"` and returns `"pause_for_plan_approval"`.
     - Else -> returns `"run_research"`.
  3. `@listen(or_("run_research", "resume_plan_approved", "trigger_revision")) async def run_research_and_analysis(self)`:
     - Runs **Research Crew** via `await research_crew.akickoff(...)`.
     - If `self.state.evidence_bundle` splits into independent technical & quantitative domains (or optional parallel enrichment), runs **Analysis Crew** via `await analysis_crew.akickoff(...)`.
     - *(Parallel Flow Branching Option)*: When a research plan identifies independent entity/topic sub-tracks, the Flow can fan out `research_crew.akickoff_for_each(sub_track_inputs)` concurrently and merge with `@listen(and_(...))` before Analysis Crew.
  4. `@listen(run_research_and_analysis) async def run_knowledge_and_report(self)`:
     - Runs **Knowledge Crew** via `await knowledge_crew.akickoff(...)` producing `knowledge_reconciliation` and `draft_report`.
  5. `@listen(run_knowledge_and_report) async def run_quality_assurance(self)`:
     - Runs **Quality Assurance Crew** via `await qa_crew.akickoff(...)` producing `fact_check` and `evaluation`.
  6. `@router(run_quality_assurance) def route_after_qa(self)`:
     - If `not self.state.evaluation.passed` AND `self.state.self_correction_iteration < self.state.max_self_correction_iterations`:
       - Increment `self_correction_iteration`, append `evaluation.revision_instructions` into planning context, and return `"trigger_revision"`.
     - Else:
       - Set `hitl_gate = "report_approval"` and return `"pause_for_report_approval"`.
  7. `@listen(or_("pause_for_plan_approval", "pause_for_report_approval")) def pause_for_hitl(self)`:
     - Transitions `research_runs.status = "awaiting_approval"` in PostgreSQL, emits `awaiting_approval` SSE event, and **returns cleanly** (freeing worker resources while state remains checkpointed in PostgreSQL).
  8. **Resume Entrypoint**: When FastAPI receives `POST /api/v1/runs/{run_id}/decision`, worker loads state via `id = run_id` and routes on `hitl_gate` + `hitl_decision`:
     - `plan_approval` + `approved` -> emits `"resume_plan_approved"` -> Research Crew.
     - `plan_approval` + `rejected` -> re-runs `Planner Agent` with `hitl_feedback`.
     - `report_approval` + `approved` -> runs `finalize_and_commit_knowledge()` (persists final report & commits verified `CandidateKnowledgeClaim` entries to PostgreSQL + Qdrant) -> `status = "completed"`.
     - `report_approval` + `rejected` -> if `human_revision_iteration < max_human_revision_iterations`, increments counter and emits `"trigger_revision"` with `hitl_feedback`; otherwise transitions to terminal `status = "rejected"`.

### 5.3 Master Flow Sequence Diagram

```mermaid
sequenceDiagram
    participant W as Worker
    participant MF as AutonomousResearchFlow
    participant PG as PostgresFlowPersistence
    participant PL as Planner Agent
    participant RC as Research Crew
    participant AC as Analysis Crew
    participant KC as Knowledge Crew
    participant QA as Quality Assurance Crew
    participant RD as Redis PubSub (SSE)

    W->>MF: await flow.akickoff(inputs={"id": run_id})
    MF->>PG: load_state(run_id)
    MF->>PL: Generate ResearchPlan
    PL-->>MF: ResearchPlan
    MF->>PG: save_state("plan_research")
    MF->>RD: publish(plan_created)

    alt Supervised Mode (Plan Gate)
        MF->>PG: save_state("pause_for_hitl", status=awaiting_approval)
        MF->>RD: publish(awaiting_approval)
        Note over W,MF: Worker exits; resumes on human decision
    end

    MF->>RC: await research_crew.akickoff()
    Note right of RC: Web Search, Doc Analysis, RAG run in parallel -> Research Agent consolidates
    RC-->>MF: ConsolidatedEvidenceBundle
    MF->>PG: save_state("run_research")

    MF->>AC: await analysis_crew.akickoff()
    Note right of AC: Technical & Data Analysts run in parallel -> Merged Analysis
    AC-->>MF: AnalysisSynthesis
    MF->>PG: save_state("run_analysis")

    MF->>KC: await knowledge_crew.akickoff()
    Note right of KC: Memory Cross-Check -> Content Generator -> Report Generator
    KC-->>MF: StructuredResearchReport + CandidateClaims
    MF->>PG: save_state("run_knowledge")

    MF->>QA: await qa_crew.akickoff()
    Note right of QA: Fact Checker -> Reviewer (with bounded delegation)
    QA-->>MF: FactCheckReport + EvaluationScorecard

    alt QA Failed AND iter < max_self_correction
        MF->>RD: publish(self_correction_triggered)
        MF->>RC: Targeted re-research with revision_instructions
    else QA Passed OR max_iter reached
        MF->>PG: save_state("pause_for_hitl", status=awaiting_approval)
        MF->>RD: publish(awaiting_approval)
    end
```

---

## 6. Structured Pydantic Outputs

All inter-stage and inter-crew handoffs enforce strict Pydantic v2 models via CrewAI's `output_pydantic` parameter and `Flow[ResearchFlowState]`:

| Model | Produced By | Key Fields |
| :--- | :--- | :--- |
| `ResearchPlan` | Planner Agent | `objective`, `sub_questions: list[SubQuestion]`, `required_tracks`, `estimated_complexity`, `assumptions` |
| `EvidenceItem` | Web / Doc / RAG Agents | `citation_id`, `source_type` (`web\|document\|knowledge`), `source_ref` (URL/doc_id/knowledge_id), `title`, `excerpt`, `location` (page/chunk), `retrieved_at` |
| `ConsolidatedEvidenceBundle` | Research Agent | `items: list[EvidenceItem]`, `coverage_by_subquestion`, `identified_gaps: list[str]` |
| `AnalysisSynthesis` | Analysis Crew | `technical_findings`, `quantitative_comparisons`, `detected_conflicts`, `analytical_gaps` |
| `KnowledgeReconciliationResult` | RAG Retrieval Agent | `matched_existing_ids`, `superseded_ids`, `novel_insights_summary` |
| `CandidateKnowledgeClaim` | Content Generator Agent | `claim_text`, `topic`, `supporting_citation_ids`, `confidence` |
| `StructuredResearchReport` | Report Generator Agent | `title`, `executive_summary`, `methodology`, `sections: list[ReportSection]`, `citations: list[EvidenceItem]`, `limitations`, `candidate_claims` |
| `FactCheckReport` | Fact Checker Agent | `claim_audits: list[ClaimAudit]`, `verified_count`, `contradicted_count`, `unverified_critical_count` |
| `EvaluationScorecard` | Reviewer Agent | `grounding_score`, `completeness_score`, `consistency_score`, `overall_score`, `passed: bool`, `revision_instructions` |

---

## 7. Error Handling, Guardrails, Retry Policies & Execution Limits

### 7.1 Layered Error Handling & Retry Policies
1. **Tool Level (`BaseTool._run`)**:
   - External search, web fetch, and Qdrant lookups catch transient HTTP/network/timeout errors, retry up to `2` times with short jittered backoff inside the adapter, and otherwise return a structured string observation (`"TOOL_ERROR: <reason>. Record as source gap and do not fabricate."`) so the CrewAI agent continues gracefully instead of crashing the whole Crew.
2. **Agent Level (`max_retry_limit` & `max_iter`)**:
   - `max_retry_limit` (`2`–`3`) handles transient Ollama API or tool-call parsing hiccups.
   - `max_iter` (`8`–`12`) bounds ReAct thought/action cycles so local Ollama models cannot loop indefinitely.
3. **Task Level (`output_pydantic` + `guardrail`)**:
   - Deterministic Python `guardrail` functions (`Task(guardrail=...)`) validate citation presence, non-empty sections, and QA consistency (e.g., blocking `passed=True` when critical claims are unverified). Returning `(False, "<corrective feedback>")` prompts CrewAI to re-run the task within retry bounds.
4. **Flow Level (`@persist` + Watchdog)**:
   - Unhandled exceptions during any Crew step preserve the last valid checkpoint in PostgreSQL (`PostgresFlowPersistence`), transition `research_runs.status = "failed"`, emit a `run_failed` SSE event, and allow manual resume/retry from the last completed stage.

### 7.2 Execution Limits Summary

| Scope | Control Parameter | Default Value | Purpose |
| :--- | :--- | :--- | :--- |
| **Agent** | `max_iter` | `8`–`12` (by role) | Prevents infinite ReAct loops on local LLMs |
| **Agent** | `max_retry_limit` | `2` (tools: `3`) | Recovers from transient Ollama/tool faults |
| **Agent** | `max_execution_time` | `120s`–`240s` | Hard wall-clock cap per agent invocation |
| **Crew** | `max_rpm` | `20`–`30` | Protects local Ollama GPU & external search quotas |
| **Flow** | `max_self_correction_iterations` | `2` | Caps automated QA revision loops (`OQ-06`) |
| **Flow** | `max_human_revision_iterations` | `2` | Caps HITL rejection-to-revision cycles (`OQ-07`) |
| **Flow** | `hitl_delegation_cap` | `Reviewer -> Fact Checker` only | Prevents uncontrolled multi-agent delegation storms |
