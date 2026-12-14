# Requirements Specification: Autonomous AI Research & Intelligence Platform

**Document Status:** Draft for Review (Layer 01: Project Foundation)  
**Last Updated:** 2026-12-14  
**Related Documents:** [project-overview.md](file:///home/hari/projects/autonomous-ai-researcher/specs/project-overview.md), [progress.md](file:///home/hari/projects/autonomous-ai-researcher/progress.md)

---

## 1. Business Requirements

| ID | Business Requirement | Measurable Success Indicator |
| :--- | :--- | :--- |
| **BR-01** | **Accelerate Deep Research** | Reduce manual multi-source research and synthesis time by automating planning, search, document retrieval, and drafting. |
| **BR-02** | **Ensure Evidence-Backed Reliability** | Every substantive claim in a generated report must link to verifiable source references (uploaded documents, external URLs/APIs, or prior verified knowledge). |
| **BR-03** | **Maintain Data Sovereignty & Privacy** | Support local/self-hosted LLM and embedding inference via Ollama and local vector/relational storage so sensitive documents need not leave the deployment boundary unless external search is enabled. |
| **BR-04** | **Preserve Institutional Knowledge** | Capture validated research findings into long-term knowledge so subsequent research tasks reuse prior intelligence instead of starting from zero. |
| **BR-05** | **Enforce Human Oversight & Governance** | Provide Human-in-the-Loop (HITL) checkpoints allowing authorized reviewers to inspect findings and approve or reject outputs before finalization. |
| **BR-06** | **Provide Full Auditability & Observability** | Persist run histories, agent decisions, evaluation scores, approval records, and distributed traces (OpenTelemetry + Langfuse) for debugging, compliance, and quality auditing. |
| **BR-07** | **Deliver Production-Ready Maintainability** | Enforce typed contracts, modular boundaries, automated migrations, and automated test coverage across all critical components. |

---

## 2. Functional Requirements

### 2.1 Research Request Intake & Dynamic Planning
- **FR-01**: Users shall be able to submit a research request with a topic/prompt, optional scope/constraints, optional attached documents, and execution preferences (e.g., depth/mode — exact parameters pending `OQ-06`, `OQ-07`).
- **FR-02**: The system shall validate incoming requests using Pydantic schemas and assign a unique research run identifier (`run_id`) with initial lifecycle state (`pending` / `queued`).
- **FR-03**: A planning capability shall analyze the user's request, available attached documents, and relevant long-term knowledge to dynamically generate a structured, ordered research plan consisting of sub-questions, assigned agent roles, and candidate tools.
- **FR-04**: Research plans shall be persisted and inspectable prior to and during execution.

### 2.2 Document Upload & RAG Retrieval
- **FR-05**: Users shall be able to upload research documents via the UI/API and associate them with a research run and/or workspace library (`OQ-04`).
- **FR-06**: The system shall validate uploaded file types, file sizes, and integrity, store raw files safely, and execute an ingestion pipeline (text extraction, normalization, chunking, Ollama embedding generation, and indexing into Qdrant with metadata).
- **FR-07**: Agents shall be able to perform semantic and metadata-filtered retrieval from Qdrant to ground responses in uploaded document chunks with source document ID, title, and location/page/chunk metadata.
- **FR-08**: Document ingestion status (`uploaded`, `processing`, `indexed`, `failed`) and failure reasons shall be exposed to the user.

### 2.3 Multi-Agent Orchestration & External Tool Execution
- **FR-09**: Research execution shall be orchestrated using **CrewAI** and **CrewAI Flows**, coordinating specialized roles (e.g., Planner, Document/RAG Researcher, External Web/Tool Researcher, Knowledge Retriever, Synthesizer/Writer, Quality Evaluator/Critic).
- **FR-10**: Agents shall execute external research tools (exact initial toolset pending `OQ-03`) through standardized tool wrappers with structured inputs/outputs, timeouts, and error capture.
- **FR-11**: Execution state shall be checkpointed at Flow step boundaries so runs can pause (e.g., for HITL) and resume reliably without restarting completed work.

### 2.4 Long-Term Knowledge Management
- **FR-12**: Prior to executing new external searches, agents shall query long-term knowledge (Qdrant + structured metadata in PostgreSQL) for relevant previously verified findings.
- **FR-13**: Upon successful quality evaluation (and/or human approval — pending `OQ-05`), the system shall extract, deduplicate, and store distilled knowledge entries with provenance links (`run_id`, sources, timestamps, confidence).
- **FR-14**: Users shall be able to browse and manage stored long-term knowledge (`OQ-05`).

### 2.5 Quality Evaluation & Self-Correction
- **FR-15**: An evaluation stage shall assess intermediate findings and/or draft reports against defined quality criteria: factual grounding/citation coverage, completeness relative to the research plan, internal consistency/contradiction detection, and clarity.
- **FR-16**: If evaluation falls below a configurable threshold or identifies unsupported claims/gaps, the CrewAI Flow shall automatically trigger a **bounded self-correction loop** (re-researching missing aspects or revising the draft) up to a configurable maximum retry limit (`OQ-06`).
- **FR-17**: Every evaluation pass and correction iteration shall be recorded with scores, critique rationale, and revision deltas.

### 2.6 Human-in-the-Loop (HITL) Approval
- **FR-18**: The CrewAI Flow shall pause and transition to an `awaiting_approval` state whenever an HITL trigger condition is met (e.g., generated report ready for sign-off, low evaluation score, or configurable plan checkpoint — pending `OQ-07`).
- **FR-19**: Reviewers shall be able to inspect intermediate findings, citations, evaluation scores, and the generated draft report, and submit an explicit decision: **Approve** or **Reject** (with structured feedback/revision notes).
- **FR-20**: On **Approve**, the Flow shall finalize the report (and optionally commit long-term knowledge). On **Reject**, the Flow shall either route back to a targeted revision loop using the reviewer's feedback or mark the run `rejected`/`cancelled` per user action.

### 2.7 Structured Report Generation & Export
- **FR-21**: The system shall generate structured research reports containing at minimum: Title, Executive Summary, Methodology/Plan Summary, Key Findings (by theme/sub-question), Evidence & Citations, Limitations/Open Gaps, and Execution Metadata.
- **FR-22**: Reports shall be stored persistently in PostgreSQL (structured payload + rendered content) and viewable interactively in the React UI.
- **FR-23**: Users shall be able to download finalized (or approved) reports in supported export formats (`OQ-08`).

### 2.8 Real-Time Execution Status & Research History
- **FR-24**: Users shall be able to monitor live agent execution status, including current Flow phase, active agent/task, tool invocations, progress percentage/steps, and HITL prompts via real-time updates (`OQ-09`).
- **FR-25**: Users shall be able to view historical research runs, filter/search by status, date, or keyword, and inspect past plans, findings, approval decisions, and downloadable reports.

---

## 3. Non-Functional Requirements

| ID | Category | Requirement |
| :--- | :--- | :--- |
| **NFR-01** | **Responsiveness & Async Execution** | API endpoints submitting research runs or document ingestion must return immediately (`202 Accepted` / `201 Created`) and offload heavy work to asynchronous Redis-backed workers so the UI remains responsive. |
| **NFR-02** | **Real-Time Observability** | Status updates during active runs should reach the frontend within <= 2 seconds of state transitions. |
| **NFR-03** | **Reliability & Resumability** | Flow checkpoints and task states must survive worker restarts or HITL pauses lasting hours/days without data loss. |
| **NFR-04** | **Bounded Execution** | LLM calls, external tool calls, and self-correction loops must enforce configurable timeouts and max-iteration caps to prevent runaway execution or resource exhaustion on local Ollama hardware. |
| **NFR-05** | **Security & Secret Hygiene** | Zero hardcoded credentials; all secrets/endpoints injected via environment variables. Uploaded files and external URLs must be validated against path traversal, size abuse, and SSRF risks. |
| **NFR-06** | **Structured Logging & Tracing** | All services shall emit structured JSON logs with correlation IDs (`request_id`, `run_id`), export OpenTelemetry spans/metrics, and send LLM/agent execution traces to Langfuse. |
| **NFR-07** | **Data Integrity & Schema Evolution** | All relational schema changes must be managed via Alembic migrations; API contracts must use strict Pydantic v2 validation. |
| **NFR-08** | **Testability** | Core domain logic, CrewAI flow routing (with mocked LLM/tools), API routes, and DB/Qdrant repositories must achieve high automated Pytest coverage without requiring live external internet calls in unit tests. |
| **NFR-09** | **Containerized Portability** | The full application stack (API, worker, frontend, PostgreSQL, Qdrant, Redis, observability hooks) must start reproducibly via Docker Compose. |
| **NFR-10** | **Accessibility & Clarity** | The React + Vite UI must clearly distinguish verified citations, unverified gaps, agent statuses, and pending HITL actions. |

---

## 4. User Roles and Permissions

> **Note:** Whether authentication/RBAC is enforced in v1 or runs in single-user local mode with role scaffolding is flagged in `OQ-01`. The logical role model below establishes least-privilege boundaries.

| Role | Description | Permitted Actions |
| :--- | :--- | :--- |
| **Researcher** | Primary end user conducting research. | Submit research requests; upload/manage own documents; view live agent status; inspect findings; download approved/final reports; view research history; optionally approve/reject own runs (`OQ-02`). |
| **Reviewer / Approver** | Domain expert or lead responsible for quality sign-off. | View assigned or workspace research runs, intermediate findings, evaluation reports, and citations; approve or reject generated reports with feedback; curate/invalidate long-term knowledge (`OQ-02`). |
| **Administrator** | Platform operator configuring system behavior. | Manage users/roles; configure Ollama model mappings, external tool allowlists/rate limits, HITL policies, and retention settings; inspect system health and observability dashboards. |
| **System / Agent Worker** | Non-human background execution identity. | Execute queued jobs; read authorized documents/knowledge; invoke allowed external tools; write checkpoints, findings, traces, and draft reports. Cannot self-approve HITL gates. |

---

## 5. Main Application Use Cases & User Workflows

### Summary of Use Cases

| Use Case ID | Name | Primary Actor | Trigger |
| :--- | :--- | :--- | :--- |
| **UC-01** | Submit a Research Request | Researcher | User enters research topic/instructions in UI or API |
| **UC-02** | Upload Research Documents | Researcher | User uploads files for RAG grounding |
| **UC-03** | Execute Autonomous Research | System / Agent Worker | Queued research run picked up by CrewAI Flow worker |
| **UC-04** | View Agent Execution Status | Researcher / Reviewer | User opens active run dashboard |
| **UC-05** | Review Research Findings | Researcher / Reviewer | Run reaches findings review or HITL gate |
| **UC-06** | Approve or Reject Generated Reports | Reviewer / Researcher | Report enters `awaiting_approval` state |
| **UC-07** | Download Final Reports | Researcher / Reviewer | User exports a completed/approved report |
| **UC-08** | View Previous Research History | Researcher / Reviewer | User navigates to History / Run Archive |

---

### Detailed Main User Workflows

#### Workflow 1: Submit a Research Request (`UC-01`)
1. **Preconditions**: User has access to the Research Workspace; (optional) documents are already uploaded or attached inline.
2. **Primary Flow**:
   1. User enters a research prompt/question, optional title, target depth/HITL mode, and selects attached documents (if any).
   2. Frontend validates non-empty input and submits `POST` request to FastAPI.
   3. Backend validates payload via Pydantic, creates a `research_runs` record (`status = queued`), enqueues the job in Redis, and returns `run_id`.
   4. UI redirects to the Run Status view showing queued/initializing state.
3. **Alternate / Edge Cases**:
   - Empty or oversized prompt -> `422 Validation Error` with clear field error.
   - Referenced document ID does not exist or is still failing ingestion -> reject or warn user before queueing.
   - Redis queue unavailable -> return `503 Service Unavailable` without creating orphaned active runs.

#### Workflow 2: Upload Research Documents (`UC-02`)
1. **Preconditions**: Supported document formats and size limits are configured.
2. **Primary Flow**:
   1. User selects one or more files in the UI (Document Library or Research Request form) and uploads them.
   2. FastAPI validates MIME type, extension, and file size, computes content hash (deduplication/integrity check), stores the raw file, and records metadata (`status = uploaded`).
   3. Background ingestion worker extracts text, splits into overlapping chunks, generates embeddings via Ollama, and upserts vectors + metadata into Qdrant.
   4. Document status updates to `indexed` (with chunk count) and becomes available for RAG retrieval.
3. **Alternate / Edge Cases**:
   - Unsupported file format or exceeds max size -> immediate `400`/`413` error.
   - Password-protected, scanned image-only (if OCR disabled), or corrupt PDF -> mark document `failed` with actionable error message (`"No extractable text found"`).
   - Duplicate file uploaded -> detect via hash and either reuse or version cleanly (`OQ-04`).
   - Ollama embedding model offline -> retry with backoff, then mark `failed` if exhausted.

#### Workflow 3: Execute Autonomous Research (`UC-03`)
1. **Preconditions**: `run_id` is queued in Redis; Ollama, PostgreSQL, Qdrant, and configured external tools are reachable.
2. **Primary Flow**:
   1. Worker dequeues `run_id`, sets `status = planning`, and initializes CrewAI Flow state + OpenTelemetry/Langfuse trace context.
   2. **Planning**: Planner Agent inspects prompt, attached document summaries, and relevant long-term knowledge to generate a dynamic Research Plan.
   3. **Execution**: CrewAI Flow dispatches specialized agents (RAG Retriever, External Tool Researcher, Knowledge Retriever) per plan tasks, emitting progress events.
   4. **Synthesis**: Synthesizer Agent compiles structured findings with inline citations into a draft report.
   5. **Evaluation & Self-Correction**: Quality Evaluator Agent scores grounding, completeness, and consistency. If below threshold and `iteration < max_iterations`, Flow loops back to targeted re-research/revision.
   6. **HITL Gate**: If HITL approval is required (always or triggered by policy), Flow checkpoints state, sets `status = awaiting_approval`, and notifies user.
3. **Alternate / Edge Cases**:
   - External search tool returns zero results or times out -> agent records source gap, tries fallback strategy/tool if configured, and notes limitation in report rather than fabricating facts.
   - Contradictory evidence across sources -> evaluator flags conflict explicitly in Findings and may trigger HITL review.
   - Self-correction budget exhausted without passing threshold -> transition to `awaiting_approval` with warning flag (low-confidence draft) instead of infinite looping.
   - Fatal infrastructure error (e.g., Ollama unreachable) -> checkpoint last valid step, mark `status = failed` with diagnostic error, allow retry/resume.

#### Workflow 4: View Agent Execution Status (`UC-04`)
1. **Preconditions**: User opens an active or recently started `run_id`.
2. **Primary Flow**:
   1. UI loads current run snapshot from REST API and subscribes to real-time event stream (`SSE` or `WebSocket`, `OQ-09`).
   2. UI displays current Flow phase (`planning`, `researching`, `evaluating`, `revising`, `awaiting_approval`, `completed`, `failed`), generated research plan steps, active agent name, recent tool calls/status, and elapsed time.
   3. As worker publishes events to Redis Pub/Sub, API streams updates to the UI timeline in real time.
3. **Alternate / Edge Cases**:
   - Stream disconnects temporarily -> UI auto-reconnects and reconciles missed events via sequence ID / snapshot refetch.
   - Long-running local LLM inference -> show heartbeat/active-step indicator so user knows the worker has not stalled.

#### Workflow 5: Review Research Findings (`UC-05`)
1. **Preconditions**: Run has produced intermediate findings and/or a draft report (e.g., in `awaiting_approval` or `completed` state).
2. **Primary Flow**:
   1. User opens the Findings & Evidence view for `run_id`.
   2. UI presents synthesized sections alongside clickable citations (linking to exact document chunk snippets/page numbers or external URLs/snippets), evaluation scorecard, detected contradictions/limitations, and revision history.
   3. User inspects evidence grounding before deciding on approval.
3. **Alternate / Edge Cases**:
   - External URL is no longer live -> UI displays cached retrieved excerpt captured at research time.
   - Findings contain low-confidence or unverified items -> clearly visually badged.

#### Workflow 6: Approve or Reject Generated Reports (`UC-06`)
1. **Preconditions**: Run is in `awaiting_approval` state; user has approval permission.
2. **Primary Flow (Approve)**:
   1. User clicks **Approve** (optionally adding reviewer notes).
   2. API records approval audit entry (`reviewer_id`, timestamp, decision, notes) and signals the CrewAI Flow to resume.
   3. Flow finalizes the report (`status = completed`), commits eligible verified findings to Long-Term Knowledge (`OQ-05`), and notifies the UI.
3. **Alternate Flow (Reject with Revision Feedback)**:
   1. User clicks **Reject / Request Changes** and provides specific feedback (e.g., *"Verify 2025 pricing figures and exclude blog sources"*).
   2. API records rejection feedback and resumes/re-queues Flow into a revision iteration (if within revision limits) or marks the run `rejected` (`OQ-07`).
4. **Edge Cases**:
   - Concurrent approval/rejection clicks by two users -> optimistic locking / atomic state transition ensures only the first decision applies; second receives `409 Conflict`.
   - User clicks Approve on an already completed/cancelled run -> `409 Conflict`.

#### Workflow 7: Download Final Reports (`UC-07`)
1. **Preconditions**: Run has a finalized/approved (or explicitly downloadable draft, per `OQ-08`) report.
2. **Primary Flow**:
   1. User selects export format (e.g., Markdown, JSON, PDF, DOCX — pending `OQ-08`) from the Report View.
   2. Backend fetches the persisted report, formats/renders the requested artifact with proper `Content-Type` and `Content-Disposition` headers, and streams the file download.
3. **Alternate / Edge Cases**:
   - Attempt to download a finalized export while report is still `rejected` or `failed` -> blocked or watermarked as draft (`OQ-08`).
   - Unsupported export format requested -> `400 Bad Request`.

#### Workflow 8: View Previous Research History (`UC-08`)
1. **Preconditions**: User is authenticated (if auth enabled) and navigates to the History view.
2. **Primary Flow**:
   1. UI requests paginated run list with optional filters (status, date range, search query).
   2. User sees summary cards/table (Title, Status, Created/Completed timestamps, Quality Score, Approval Status).
   3. Selecting any historical run opens its full Research Plan, Findings, Execution Trace summary, Approval audit log, and Report.
3. **Alternate / Edge Cases**:
   - Empty history -> helpful empty state prompting user to submit first research request.
   - Deleted source document referenced by an old report -> report remains intact using stored citation snapshots/excerpts, marking original file as deleted.

---

## 6. System Boundaries

### 6.1 In-Scope (Platform Boundary)
- React + Vite single-page web application.
- FastAPI REST & real-time streaming backend.
- Async worker runtime executing CrewAI & CrewAI Flows.
- Document ingestion & RAG pipeline backed by Qdrant and Ollama embeddings.
- Long-term knowledge extraction, storage, and semantic retrieval.
- PostgreSQL persistence & Alembic schema migrations.
- Redis task queue, cache, and event pub/sub.
- OpenTelemetry instrumentation and Langfuse LLM tracing integration.
- Docker Compose orchestration for local/single-node deployment.

### 6.2 Out-of-Scope (Unless Explicitly Added Later)
- Model training, fine-tuning, or RLHF pipelines for Ollama weights.
- Commercial billing, metering, or subscription management.
- Native iOS/Android mobile applications.
- Arbitrary untrusted user code execution (e.g., running arbitrary Python scripts generated by agents without a dedicated sandbox).
- Enterprise SSO/LDAP integration beyond standard auth selected in `OQ-01`.

### 6.3 External Interfaces & Trust Boundaries
1. **User Browser <-> FastAPI**: Untrusted input boundary (auth tokens, prompts, file uploads).
2. **Worker <-> Ollama**: Internal/host network boundary for LLM and embedding calls.
3. **Worker <-> External Web / Search APIs**: Outbound untrusted network boundary (rate limits, malicious/unexpected HTML, SSRF risks).
4. **Backend / Worker <-> PostgreSQL, Qdrant, Redis**: Trusted internal data plane (authenticated via env-configured credentials).
5. **Backend / Worker <-> Langfuse / OTel Collector**: Telemetry export boundary (must avoid leaking raw secrets/PII unintentionally).

---

## 7. Assumptions and Constraints

### 7.1 Technical Constraints
- **TC-01**: Backend and orchestration must use **Python 3.12+**, **FastAPI**, **Pydantic**, **SQLAlchemy**, **Alembic**, **CrewAI**, and **CrewAI Flows**.
- **TC-02**: Persistence and infra must use **PostgreSQL**, **Qdrant**, **Redis**, **Ollama**, and **Docker Compose**.
- **TC-03**: Frontend must use **React + Vite**.
- **TC-04**: Observability must use **OpenTelemetry** and **Langfuse**; testing must use **Pytest**.
- **TC-05**: Local Ollama models have finite context windows and slower token throughput compared to frontier cloud APIs; prompts, chunking, and concurrency must respect local hardware limits.

### 7.2 Provisional Assumptions (To Be Confirmed via Open Questions)
- **AS-01**: Target deployment in v1 is single-node Docker Compose (with Ollama either in Compose or on the host machine).
- **AS-02**: English is the primary language for UI and prompts initially.
- **AS-03**: External research tools should work out-of-the-box with free/local options or optional env-configured API keys, without hardcoding any vendor credentials.

---

## 8. Risks, Dependencies, and Edge Cases

### 8.1 Key Risks & Mitigations

| Risk | Impact | Likelihood | Mitigation |
| :--- | :--- | :--- | :--- |
| **Local LLM weak tool-calling / JSON adherence** | Flow crashes or malformed plans | High | Enforce Pydantic output parsing with retry/repair prompts; support model-per-agent configuration (`OQ-02b`). |
| **LLM Hallucination or Ungrounded Claims** | Inaccurate research reports | High | Dedicated Quality Evaluator checking citation coverage + HITL approval gate + explicit "unverified" flagging. |
| **Unbounded Self-Correction Loops** | Run hangs / wastes GPU | Medium | Hard `max_iterations` and per-run wall-clock timeout enforced in Flow state. |
| **External Web Scraping / SSRF Abuse** | Security breach or hangs | Medium | URL validation blocking private/loopback IP ranges, strict request timeouts, max content-length caps. |
| **Corrupt or Scanned-Image PDFs** | Silent empty RAG context | Medium | Detect zero extracted text during ingestion and mark document `failed` with clear feedback. |
| **HITL Checkpoint Staleness** | Resume fails after restart/code change | Medium | Persist versioned serializable Flow state in PostgreSQL rather than in-memory only. |

### 8.2 External Dependencies
- **Ollama service** with pulled chat/reasoning and embedding models.
- **PostgreSQL**, **Qdrant**, and **Redis** services healthy.
- **External search/web endpoints** (subject to internet access and provider rate limits).
- **Langfuse** instance (self-hosted or external) and OTel collector (optional fallback to no-op/console exporter when disabled).

### 8.3 Critical Edge Cases to Handle
1. Uploading an empty, corrupt, unsupported, or duplicate document.
2. Submitting a research request whose attached document is still indexing (must wait or clearly block/queue dependency).
3. Zero relevant chunks in Qdrant AND external search rate-limited/unavailable -> produce transparent partial report stating information gaps rather than fabricating.
4. Contradictory evidence between uploaded internal PDFs and external web sources -> surface contradiction explicitly to Evaluator and HITL Reviewer.
5. Worker crash mid-research -> job recovers cleanly or transitions to `failed` with resumable checkpoint rather than remaining stuck in `running` forever.
6. Simultaneous HITL approval/rejection requests -> atomic state transition prevents duplicate execution or double-commit to long-term knowledge.
7. Reviewer rejects report repeatedly -> enforce max human-revision cycles or allow explicit terminal `rejected` state.

---

## 9. Acceptance Criteria (Layer 01 & Functional Baseline)

### 9.1 Layer 01 Specification Acceptance Criteria
- **AC-L1-01**: All 10 required Layer 01 specification sections and all 8 main user workflows are documented under `specs/`.
- **AC-L1-02**: No application code has been written prior to approval.
- **AC-L1-03**: Ambiguous or missing requirements are explicitly identified as Open Questions rather than silently assumed.

### 9.2 Platform Functional Acceptance Criteria (Target Verification Baseline)
- **AC-01 (Request Submission)**: Submitting a valid research request persists a run in PostgreSQL, enqueues a task in Redis, and returns a valid `run_id` within < 500ms; invalid requests fail with structured `422` validation errors.
- **AC-02 (Document Ingestion & RAG)**: Uploading a valid supported document extracts text, creates embeddings via Ollama, indexes chunks in Qdrant, updates status to `indexed`, and returns relevant cited chunks for queries; invalid/empty files fail gracefully with status `failed`.
- **AC-03 (Dynamic Planning & Execution)**: Starting a run produces an inspectable multi-step plan and executes CrewAI Flow tasks across specialized agents with persisted state transitions.
- **AC-04 (External Tools & Long-Term Knowledge)**: Agents retrieve prior verified knowledge when relevant, execute configured external tools safely within timeout/SSRF bounds, and gracefully report source failures without fabricating data.
- **AC-05 (Evaluation & Self-Correction)**: An intentionally incomplete or ungrounded draft triggers the Quality Evaluator to fail the check and invoke a bounded self-correction cycle, terminating within `max_iterations`.
- **AC-06 (Live Status)**: The UI receives real-time status updates reflecting phase, active agent, and completion/HITL state transitions.
- **AC-07 (HITL Governance)**: A run reaching an HITL gate pauses in `awaiting_approval`; Approve finalizes the report and records an audit trail; Reject with feedback triggers revision or terminal rejection; duplicate concurrent decisions return `409 Conflict`.
- **AC-08 (Reports & Export)**: Finalized reports render structured sections with traceable citations in the UI and download cleanly in all approved export formats.
- **AC-09 (History)**: Previous runs remain searchable/filterable and inspectable with their plans, findings, approval logs, and reports intact.
- **AC-10 (Observability)**: Every run emits correlated structured logs, OpenTelemetry traces, and Langfuse traces without exposing secrets.

---

## 10. Identified Missing Requirements & Clarification Questions

Before proceeding to **Layer 02 / Architecture Design**, please clarify the following open items:

- **OQ-01 (Auth & Tenancy)**: Should v1 support **single-user/no-auth local mode**, **multi-user shared workspace with JWT auth**, or **strict per-user/multi-tenant isolation** (isolating runs, documents, and long-term knowledge)?
- **OQ-02 (Roles & HITL Separation)**: Should a Researcher be allowed to approve/reject their own research reports, or must `Reviewer/Approver` be a distinct role? Also, which Ollama models (chat/reasoning + embedding) should be default, and can different agents use different models?
- **OQ-03 (External Tools)**: Which external research tools should be included in v1? (e.g., DuckDuckGo/SearXNG, arXiv, Wikipedia, web page scraping via trafilatura/httpx, Tavily/Serper via optional API key?) Any domain allowlist/blocklist requirements?
- **OQ-04 (Document Formats, Limits & Storage)**: Which exact file formats must v1 support (e.g., PDF, Markdown, TXT, DOCX, CSV), what max file size / files-per-run limit should apply, where should raw files live (local Docker volume vs. S3/MinIO), and should documents be scoped per-run, global library, or both?
- **OQ-05 (Long-Term Knowledge Policy)**: What is stored in long-term knowledge (atomic verified claims, report summaries, or both), when is it written (auto after evaluation pass vs. only after human approval), and do users need UI CRUD (view/edit/delete) over long-term knowledge?
- **OQ-06 (Evaluation & Self-Correction Budget)**: What default `max_iterations` cap (e.g., 2 or 3) and minimum quality threshold should govern self-correction loops?
- **OQ-07 (HITL Triggers & Behavior)**: When should HITL pause execution? (Always after planning? Only on final report? On low evaluation score? Configurable per request such as `autonomous` vs. `supervised`?) When rejected with feedback, should it trigger an automated revision loop (up to a limit) or terminate as `rejected`?
- **OQ-08 (Report Export Formats)**: Which downloadable formats are required in v1 (`Markdown`, `JSON`, `PDF`, `DOCX`), and should unapproved drafts be downloadable or restricted until approved?
- **OQ-09 (Streaming & Deployment/Observability)**: Do you prefer **SSE** or **WebSockets** for live agent status updates? Should **Langfuse** and **Ollama** be included as services in `docker-compose.yml` or connected as external/host services via env vars?
