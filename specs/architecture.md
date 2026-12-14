# System Architecture: Autonomous AI Research & Intelligence Platform

**Document Status:** Draft for Review (Layer 02: System Architecture)  
**Last Updated:** 2026-12-14  
**Related Documents:** [project-overview.md](file:///home/hari/projects/autonomous-ai-researcher/specs/project-overview.md), [requirements.md](file:///home/hari/projects/autonomous-ai-researcher/specs/requirements.md), [progress.md](file:///home/hari/projects/autonomous-ai-researcher/progress.md)

---

## 1. High-Level Architecture Diagram

```mermaid
flowchart TB
    User["User Browser (Researcher / Reviewer / Admin)"]

    subgraph ClientTier["Presentation Tier"]
        FE["React + Vite Frontend SPA"]
    end

    subgraph AppTier["Application & Orchestration Tier"]
        API["FastAPI Backend (REST + SSE + Auth)"]
        Worker["Async Worker Runtime (CrewAI Flows + Ingestion)"]
    end

    subgraph DataTier["Persistence & Messaging Tier"]
        PG[("PostgreSQL (System of Record + Flow Checkpoints)")]
        QD[("Qdrant (Document Chunks & Long-Term Knowledge Vectors)")]
        RD[("Redis (Job Queue + Locks + Pub/Sub + Cache)")]
        FS[("Shared Volume / Object Storage (Raw Uploads & Exports)")]
    end

    subgraph ExternalTier["AI, External Tools & Observability"]
        OL["Ollama (Reasoning, Chat & Embedding Models)"]
        EXT["External Research APIs & Web Sources (Search / arXiv / HTTP)"]
        OTEL["OpenTelemetry Collector / Backend"]
        LF["Langfuse (LLM & Agent Trace Observability)"]
    end

    User -->|HTTPS / REST + SSE| FE
    FE -->|"/api/v1/* (JSON + SSE)"| API

    API -->|SQLAlchemy Async| PG
    API -->|Enqueue Jobs + Subscribe Events| RD
    API -->|Store Uploads / Read Exports| FS
    API -->|Semantic Search / Admin| QD

    RD -->|Dequeue Jobs| Worker
    Worker -->|Publish Run Events| RD
    Worker -->|Persist State, Findings, Reports| PG
    Worker -->|Upsert & Query Vectors| QD
    Worker -->|Read Raw Docs| FS

    Worker -->|LLM & Embeddings| OL
    Worker -->|Guarded HTTP / Search| EXT

    API -->|OTLP Spans & Metrics| OTEL
    Worker -->|OTLP Spans & Metrics| OTEL
    Worker -->|Agent & Generation Traces| LF
```

---

## 2. Component Architecture

### 2.1 Component Responsibilities

1. **React + Vite Frontend (`frontend`)**
   - Renders the Research Workspace, Document Library, Live Execution Monitor, Findings & Citation Inspector, HITL Approval Console, Report Viewer/Downloader, Long-Term Knowledge Explorer, and Research History.
   - Communicates exclusively with FastAPI over `/api/v1/*` REST endpoints and consumes live execution events via Server-Sent Events (SSE).
   - Holds short-lived auth tokens in memory/session and never communicates directly with PostgreSQL, Qdrant, Redis, or Ollama.

2. **FastAPI Backend (`api`)**
   - Serves as the single API gateway, enforcing Pydantic v2 request/response validation, JWT authentication, RBAC authorization, and rate limiting.
   - Handles synchronous metadata CRUD (history, reports, documents, knowledge browsing), file upload reception, and report export rendering.
   - Triggers asynchronous workflows by persisting initial state in PostgreSQL and enqueuing tasks to Redis.
   - Subscribes to Redis Pub/Sub channels to stream real-time SSE updates to connected browsers.

3. **Async Worker Runtime (`worker`)**
   - Consumes background jobs from Redis queues across two primary workloads:
     - **Document Ingestion Pipeline**: Extracts text, chunks documents, generates Ollama embeddings, and indexes vectors into Qdrant.
     - **CrewAI Flows Orchestrator**: Executes multi-agent research flows, coordinates tool calls, runs evaluation and bounded self-correction, checkpoints state into PostgreSQL, and pauses/resumes at HITL gates.
   - Emits granular progress events to Redis Pub/Sub and persists durable event logs in PostgreSQL.

4. **AI & Knowledge Services (`rag` & `knowledge` modules inside backend/worker)**
   - **RAG Service**: Performs hybrid/filtered vector retrieval over `document_chunks` in Qdrant and maps retrieved point payloads back to PostgreSQL document metadata and citation snippets.
   - **Long-Term Knowledge Service**: Retrieves prior verified knowledge before research begins, deduplicates new claims after evaluation/approval, and synchronizes canonical PostgreSQL records with Qdrant `knowledge_entries`.

5. **Data Stores (`postgres`, `qdrant`, `redis`, `storage`)**
   - **PostgreSQL**: ACID source of truth for users, workspaces, research runs, plans, CrewAI Flow checkpoints, citations, evaluation scorecards, approval decisions, reports, and knowledge metadata.
   - **Qdrant**: High-performance vector database storing document chunk embeddings and long-term knowledge embeddings with workspace/run payload filters.
   - **Redis**: Ephemeral task queue, distributed execution locks, rate-limit counters, and Pub/Sub event broker.
   - **Object Storage (`storage` volume)**: Persistent storage for uploaded files (addressed by internal UUID/SHA-256 keys) and optionally cached rendered exports.

6. **Observability Stack (`OpenTelemetry` + `Langfuse`)**
   - Correlates HTTP requests, Redis job boundaries, SQL queries, Qdrant calls, and multi-agent LLM generations under shared `trace_id` and `run_id` tags.

---

## 3. Application Module Structure

The repository will maintain strict separation between **API/Web**, **Domain/Schemas**, **Orchestration (CrewAI)**, **Infrastructure Adapters**, and **Frontend**:

```text
autonomous-ai-researcher/
├── docker-compose.yml
├── .env.example
├── specs/                              # SDD Specifications & ADRs
│   └── decisions/
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── migrations/                     # Alembic DB migrations
│   ├── app/
│   │   ├── main.py                     # FastAPI app factory, lifespan, middleware
│   │   ├── core/                       # Config (Pydantic Settings), logging, security, exceptions
│   │   │   ├── config.py
│   │   │   ├── logging.py
│   │   │   ├── security.py             # JWT, password hashing, RBAC dependencies
│   │   │   ├── exceptions.py           # Typed domain error hierarchy
│   │   │   └── telemetry.py            # OpenTelemetry & Langfuse setup
│   │   ├── db/                         # SQLAlchemy engine, session, base models, repositories
│   │   │   ├── session.py
│   │   │   ├── models/                 # ORM models (User, Run, Document, Checkpoint, Report, Knowledge, Approval)
│   │   │   └── repositories/           # Data access repositories (SOLID / Repository pattern)
│   │   ├── schemas/                    # Pydantic v2 API & domain DTOs
│   │   ├── api/                        # FastAPI routers (thin HTTP controllers)
│   │   │   ├── deps.py
│   │   │   └── v1/
│   │   │       ├── auth.py
│   │   │       ├── runs.py             # Submit, status, history, cancel, HITL decision, SSE stream
│   │   │       ├── documents.py        # Upload, list, status, delete
│   │   │       ├── reports.py          # View & export (MD/JSON/PDF)
│   │   │       ├── knowledge.py        # Browse, search, curate long-term knowledge
│   │   │       └── health.py
│   │   ├── services/                   # Application business services
│   │   │   ├── run_service.py          # Run lifecycle, HITL state transitions, job dispatch
│   │   │   ├── document_service.py     # Upload validation, hash dedup, ingestion dispatch
│   │   │   ├── report_service.py       # Report assembly & export formatting
│   │   │   ├── knowledge_service.py    # Long-term knowledge retrieval, dedup, commit
│   │   │   └── event_bus.py            # Redis Pub/Sub + persisted run_events writer
│   │   ├── rag/                        # Document parsing, chunking, embeddings, Qdrant client
│   │   │   ├── extractors.py           # PDF, DOCX, MD, TXT, CSV extractors
│   │   │   ├── chunker.py
│   │   │   ├── embeddings.py           # Ollama embedding client
│   │   │   └── vector_store.py         # Qdrant collection & filtered search adapter
│   │   ├── tools/                      # External research tools & SSRF-hardened HTTP client
│   │   │   ├── safe_http.py            # SSRF guard, IP blocking, size/timeout limits
│   │   │   ├── registry.py             # Pluggable tool registry
│   │   │   └── providers/              # DuckDuckGo/SearXNG, arXiv, Wikipedia, WebFetch, Tavily/Serper
│   │   ├── orchestration/              # CrewAI Agents, Tasks, Crews & CrewAI Flows
│   │   │   ├── llm_registry.py         # Role-based Ollama LLM routing + schema repair
│   │   │   ├── state.py                # Serializable ResearchFlowState (Pydantic)
│   │   │   ├── agents.py               # Planner, RAG Researcher, Web Researcher, Knowledge Analyst, Synthesizer, Evaluator
│   │   │   ├── crews.py                # Task/Crew builders
│   │   │   └── research_flow.py        # CrewAI Flow (@start, @listen, @router) + DB checkpointing
│   │   ├── storage/                    # StorageBackend abstraction (LocalVolume / S3)
│   │   └── worker/                     # Redis worker entrypoint & job handlers
│   │       ├── main.py
│   │       └── tasks.py                # execute_research_run, resume_research_run, ingest_document
│   └── tests/
│       ├── unit/
│       ├── integration/
│       └── acceptance/
└── frontend/
    ├── package.json
    ├── vite.config.ts
    └── src/
        ├── api/                        # Typed REST client + SSE hook
        ├── auth/                       # Auth context & protected routes
        ├── components/                 # Reusable UI components (Timeline, CitationCard, Scorecard, HITLPanel)
        ├── pages/                      # Workspace, RunMonitor, DocumentLibrary, KnowledgeExplorer, History, ReportView
        └── types/                      # TypeScript interfaces aligned with OpenAPI schemas
```

### Module Responsibility Summary
- **`api/v1/*`**: HTTP transport only (parse/validate request, check auth/RBAC, delegate to `services/*`, map domain exceptions to HTTP errors). No business logic or SQL inside routers.
- **`services/*`**: Coordinate transactions, enforce domain invariants (e.g., optimistic HITL transitions), enqueue Redis jobs, and publish domain events.
- **`db/repositories/*`**: Encapsulate SQLAlchemy queries so services remain testable and decoupled from ORM internals.
- **`rag/*`**: Pure document extraction, chunking, Ollama embedding calls, and Qdrant vector operations.
- **`tools/*`**: Isolated external research adapters wrapped with `safe_http.py` SSRF protection and rate limiting.
- **`orchestration/*`**: CrewAI agents, structured output schemas, and the deterministic `ResearchFlow` state machine.
- **`worker/*`**: Owns job dequeuing, distributed locking, OTel/Langfuse context restoration, and calling `orchestration` or `rag`.

---

## 4. Communication: React <-> FastAPI <-> CrewAI Flows

### 4.1 How React Communicates with FastAPI
1. **Commands & Queries (HTTPS REST + JSON)**:
   - React sends authenticated `fetch` requests with `Authorization: Bearer <access_token>` to `/api/v1/...` (e.g., `POST /api/v1/runs`, `POST /api/v1/documents`, `POST /api/v1/runs/{run_id}/decision`).
   - FastAPI returns immediately for long-running work (`202 Accepted` with `{ run_id, status: "queued" }`).
2. **Real-Time Status Streaming (Server-Sent Events - SSE)**:
   - React opens an SSE connection to `GET /api/v1/runs/{run_id}/events`.
   - FastAPI validates access to `run_id`, sends any recent missed `run_events` from PostgreSQL (if `Last-Event-ID` or `after_seq` is supplied), and subscribes to Redis Pub/Sub channel `run:events:{run_id}`.
   - Every agent milestone (`plan_created`, `task_started`, `tool_called`, `evaluation_completed`, `awaiting_approval`, `completed`, `failed`) arrives at the browser in real time without polling.

### 4.2 How FastAPI Triggers & Resumes CrewAI Flows
1. **Triggering a Run**:
   - `RunService.create_run()` writes a `research_runs` row (`status = 'queued'`) and initial `ResearchFlowState` snapshot in PostgreSQL, then pushes `{ "job_type": "start_run", "run_id": "...", "traceparent": "..." }` onto the Redis job queue.
   - The `worker` process pops the job, acquires a Redis distributed lock (`lock:run:{run_id}`) to guarantee single-worker ownership, hydrates `ResearchFlowState` from PostgreSQL, and invokes `ResearchFlow.kickoff()`.
2. **Pausing & Resuming for HITL**:
   - When the Flow reaches an approval gate, it persists the checkpointed state (`checkpoint_stage`, `state_json`) to PostgreSQL, sets `status = 'awaiting_approval'`, emits an `awaiting_approval` SSE event, and **exits cleanly** so the worker slot is freed.
   - When the reviewer calls `POST /api/v1/runs/{run_id}/decision`, FastAPI atomically validates and updates PostgreSQL (`WHERE status = 'awaiting_approval'`), records the decision/feedback, and enqueues `{ "job_type": "resume_run", "run_id": "..." }` to Redis.
   - A worker picks up `resume_run`, reloads the checkpoint + reviewer feedback from PostgreSQL, and resumes the CrewAI Flow from the exact post-HITL stage.

---

## 5. Agent Orchestration Architecture (CrewAI & CrewAI Flows)

```mermaid
stateDiagram-v2
    [*] --> Queued
    Queued --> Planning: Worker dequeues start_run
    Planning --> PlanApprovalGate: Supervised mode
    Planning --> Researching: Autonomous mode

    PlanApprovalGate --> Researching: Human Approves Plan
    PlanApprovalGate --> Planning: Human Edits / Rejects Plan

    Researching --> Synthesizing: RAG + Knowledge + External Tools complete
    Synthesizing --> Evaluating: Draft report generated

    Evaluating --> SelfCorrecting: Score < threshold AND iter < max_iter
    SelfCorrecting --> Researching: Targeted gap queries

    Evaluating --> ReportApprovalGate: Score >= threshold OR iter == max_iter
    ReportApprovalGate --> Finalizing: Human Approves Report
    ReportApprovalGate --> SelfCorrecting: Human Rejects with Feedback (if iter < max)
    ReportApprovalGate --> Rejected: Human Rejects (terminal)

    Finalizing --> Completed: Persist Report + Commit Long-Term Knowledge
    Completed --> [*]
    Rejected --> [*]
    Planning --> Failed: Unrecoverable Error
    Researching --> Failed: Unrecoverable Error
    Evaluating --> Failed: Unrecoverable Error
```

### Specialized Agents & Crew Design

| Agent Role | Responsibility | Tools / Sources |
| :--- | :--- | :--- |
| **Research Planner Agent** | Decomposes prompt into ordered sub-questions, selects source strategies (RAG vs. external vs. prior knowledge), outputs structured `ResearchPlan`. | Prior knowledge summary, attached doc metadata |
| **Knowledge Retrieval Analyst** | Queries long-term knowledge in Qdrant/PostgreSQL for verified historical facts and identifies what is already known vs. stale. | `LongTermKnowledgeSearchTool` |
| **Document RAG Researcher** | Queries Qdrant `document_chunks` filtered by attached docs/workspace, extracts cited passages with page/chunk provenance. | `DocumentRAGSearchTool` |
| **External Intelligence Researcher** | Executes web searches, academic queries (arXiv/Wikipedia), and safe web page extractions for fresh external evidence. | `WebSearchTool`, `ArxivTool`, `WikipediaTool`, `SafeWebFetchTool` |
| **Report Synthesizer Agent** | Merges RAG passages, prior knowledge, and external findings into a structured `ResearchReport` with inline citation IDs and explicit uncertainty notes. | Structured citation context (no ungrounded fabrication) |
| **Quality Evaluator (Critic) Agent** | Audits draft against original query and plan: checks citation grounding, completeness, contradiction flags, and assigns `EvaluationScorecard` + `revision_instructions`. | Verification rules & retrieved evidence bundle |

### Orchestration Safeguards
- **Bounded Loops**: `iteration_count` and `human_revision_count` are stored in `ResearchFlowState` and strictly capped (`MAX_SELF_CORRECTION_ITERATIONS`, `MAX_HITL_REVISIONS`).
- **Deterministic Flow Control**: CrewAI Flows (`@start`, `@listen`, `@router`) control transitions in Python code—agents cannot infinitely recurse or bypass HITL gates via prompt injection.
- **Schema Repair**: Structured outputs (`ResearchPlan`, `EvaluationScorecard`, `ExtractedClaims`, `StructuredReport`) use Pydantic validation with bounded repair retries (`ADR-005`).

---

## 6. Data Flow Diagrams

### 6.1 Research Execution & HITL Data Flow

```mermaid
sequenceDiagram
    actor U as User (React)
    participant A as FastAPI
    participant P as PostgreSQL
    participant R as Redis
    participant W as Worker (CrewAI Flow)
    participant Q as Qdrant
    participant O as Ollama / Ext Tools

    U->>A: POST /api/v1/runs (prompt, doc_ids, mode)
    A->>P: Insert research_run (status=queued)
    A->>R: LPUSH job (start_run)
    A-->>U: 202 Accepted (run_id)
    U->>A: GET /api/v1/runs/{run_id}/events (SSE)
    A->>R: SUBSCRIBE run:events:{run_id}

    R->>W: Pop start_run
    W->>P: Load run + docs metadata
    W->>Q: Query long-term knowledge & doc chunks
    W->>O: Run Planner -> Researchers -> Synthesizer -> Evaluator
    W->>P: Save findings, draft report & Flow checkpoint (status=awaiting_approval)
    W->>R: PUBLISH awaiting_approval event
    R-->>A: Forward event
    A-->>U: SSE awaiting_approval

    U->>A: POST /api/v1/runs/{run_id}/decision (approve)
    A->>P: Atomic update (awaiting_approval -> resuming) + audit row
    A->>R: LPUSH job (resume_run)
    A-->>U: 200 OK

    R->>W: Pop resume_run
    W->>P: Load checkpoint & commit final report (status=completed)
    W->>Q: Upsert verified long-term knowledge vectors
    W->>R: PUBLISH completed event
    A-->>U: SSE completed
```

### 6.2 Document Ingestion (RAG) Data Flow

```mermaid
flowchart LR
    U["User Upload (PDF/DOCX/MD/TXT)"] --> API["FastAPI Validation (MIME, Size, SHA-256)"]
    API --> FS["Write Raw File to StorageBackend"]
    API --> PG1["PostgreSQL: Insert Document (status=uploaded)"]
    API --> RQ["Redis Queue: ingest_document"]
    RQ --> W["Worker Ingestion Job"]
    W --> EX["Text Extractor + Empty/Corrupt Guard"]
    EX --> CH["Recursive Chunker (with page/offset metadata)"]
    CH --> EM["Ollama Embedding Model (Batched)"]
    EM --> QD["Qdrant Upsert (document_chunks collection)"]
    QD --> PG2["PostgreSQL: Update Document (status=indexed, chunk_count)"]
```

---

## 7. Persistence Responsibilities: PostgreSQL vs. Qdrant vs. Redis

| Store | Data Stored | Why This Store | Consistency & Lifecycle |
| :--- | :--- | :--- | :--- |
| **PostgreSQL** | Users, roles, workspaces, `research_runs`, `research_plans`, `flow_checkpoints`, `run_events`, `documents` metadata, `citations`, `evaluation_scorecards`, `approval_decisions`, `reports`, canonical `knowledge_entries`. | ACID transactions, relational joins, optimistic locking for HITL decisions, schema evolution via Alembic. | Authoritative system of record. Never evicted; backed up regularly. |
| **Qdrant** | Two collections: `document_chunks` (uploaded RAG chunks + vectors) and `knowledge_entries` (distilled knowledge vectors). Payloads store `workspace_id`, `document_id`, `run_id`, `knowledge_id`, `status`. | Purpose-built HNSW ANN vector similarity search with fast metadata pre-filtering for tenant/run isolation. | Derived semantic index synced from PostgreSQL/ingestion; can be rebuilt from source docs & PG records. |
| **Redis** | Background job queues (`start_run`, `resume_run`, `ingest_document`), distributed run locks (`lock:run:{id}`), Pub/Sub (`run:events:{id}`), domain rate-limit counters. | Sub-millisecond queuing, atomic locks, and lightweight fan-out pub/sub for SSE. | Ephemeral operational plane. Durable checkpoints always remain in PostgreSQL. |

---

## 8. External Integration Architecture

### 8.1 Ollama Integration (`llm_registry.py` & `embeddings.py`)
- Accessed via configurable `OLLAMA_BASE_URL` (host GPU Ollama or Docker Compose `--profile ollama`).
- Separate env-configurable model bindings per logical role (`planner`, `researcher`, `synthesizer`, `evaluator`, `embedding`).
- Enforces connection timeouts, bounded retries with exponential backoff on transient HTTP 5xx/timeouts, and prompt-size budgeting to stay within model context windows.

### 8.2 External Research Tools (`tools/providers/*` + `tools/safe_http.py`)
- **Tool Registry** enables/disables providers via environment config:
  - Keyless defaults: DuckDuckGo/SearXNG search, arXiv API, Wikipedia API, static web content extractor (`httpx` + `trafilatura`).
  - Optional keyed APIs: Tavily / Serper (enabled only when API keys exist in env).
- **Guardrails**: `SafeHTTPClient` resolves DNS before connecting, rejects private/loopback/link-local/metadata IPs (`127.0.0.0/8`, `10.0.0.0/8`, `169.254.0.0/16`, `::1`, etc.) across redirects, enforces domain allow/block lists, caps download size (e.g., 2 MB), and applies Redis per-domain rate limits.

### 8.3 Observability (`OpenTelemetry` + `Langfuse`)
- **OpenTelemetry**: Auto-instruments FastAPI, SQLAlchemy, Redis, and HTTPX; injects W3C `traceparent` into Redis job payloads so worker spans link directly to the originating HTTP request span.
- **Langfuse**: Records hierarchical LLM traces (`Run -> Flow Stage -> Crew/Agent -> Generation/Tool`) tagged with `run_id`, `workspace_id`, model name, token usage, latency, and evaluation score. Graceful no-op mode when Langfuse credentials are absent.

---

## 9. Authentication & Authorization Architecture

1. **Authentication (`ADR-004`)**:
   - Standard mode (`AUTH_MODE=jwt`): Users authenticate via `POST /api/v1/auth/login` (Argon2 password verification), receiving a short-lived JWT access token and rotated refresh token.
   - Optional local dev convenience (`AUTH_MODE=local_single_user`, rejected if `ENV=production`): Binds requests to a seeded local workspace user for frictionless local evaluation.
2. **Authorization (RBAC + Resource Ownership)**:
   - Roles: `researcher`, `reviewer`, `admin`.
   - Every query to PostgreSQL and Qdrant includes `workspace_id` / `owner_id` filtering (unless `admin` inspecting system health), preventing cross-tenant document or knowledge leakage (IDOR protection).
   - **HITL Policy Enforcement**: `POST /api/v1/runs/{id}/decision` verifies the caller holds `reviewer` or `admin` (or `researcher` on own run only when `ALLOW_SELF_APPROVAL=true`).
   - **SSE Stream Auth**: `GET /api/v1/runs/{id}/events` verifies JWT authorization (via `Authorization` header using fetch-based SSE client or short-lived scoped stream token—avoiding long-lived JWTs in URL query logs).

---

## 10. Error Handling Architecture

1. **Typed Domain Exception Hierarchy (`core/exceptions.py`)**:
   - Base `AppError` subclasses: `ValidationError` (422), `AuthenticationError` (401), `PermissionDeniedError` (403), `NotFoundError` (404), `ConflictError` (409), `RateLimitError` (429), `ExternalDependencyError` (502/503).
   - FastAPI global exception handlers serialize all errors into consistent RFC-7807-style JSON (`{ type, title, status, detail, error_code, correlation_id }`) without leaking stack traces.
2. **Worker & Orchestration Resilience**:
   - **Transient Infrastructure Failures** (Ollama busy, temporary network drop): Retry with jittered exponential backoff up to `MAX_JOB_RETRIES`; if exhausted, persist checkpoint, mark run `failed` with structured `error_summary`, and route message metadata to a dead-letter list for inspection.
   - **Tool Errors**: Returned to CrewAI agents as structured tool failure observations (not unhandled crashes) so agents can try alternate queries or record a transparent source gap.
   - **Malformed LLM Structured Output**: Caught by Pydantic parser -> triggers bounded repair prompt (`MAX_PARSE_RETRIES=2`) -> degrades gracefully or fails cleanly with diagnostic trace.
   - **Stuck Run Sweeper**: Periodic worker watchdog detects runs whose distributed lock expired unexpectedly without terminal status and marks them `failed` (resumable from last checkpoint).

---

## 11. Deployment Architecture (Docker Compose)

```mermaid
flowchart LR
    subgraph DockerNet["Docker Compose Internal Network (app-net)"]
        FE["frontend (Nginx / Vite build :3000/:80)"]
        API["api (FastAPI + Uvicorn :8000)"]
        WK["worker (Python CrewAI + Ingestion xN)"]
        PG["postgres:16 (:5432)"]
        QD["qdrant:latest (:6333)"]
        RD["redis:7 (:6379)"]
        VOL[("volumes: pg_data, qdrant_data, redis_data, uploads_data")]
    end

    HostOL["Host Ollama (:11434) or --profile ollama"]
    Obs["External or --profile observability (OTel / Langfuse)"]

    FE -->|/api/*| API
    API --> PG
    API --> RD
    API --> QD
    WK --> PG
    WK --> RD
    WK --> QD
    API --- VOL
    WK --- VOL
    WK --> HostOL
    API --> Obs
    WK --> Obs
```

- **Core Services (Default `docker compose up`)**: `frontend`, `api`, `worker`, `postgres`, `qdrant`, `redis`.
- **Healthchecks & Startup Ordering**: `api` and `worker` wait on `postgres`, `qdrant`, and `redis` healthchecks; `api` startup (or dedicated `migrate` one-shot service) runs `alembic upgrade head` deterministically.
- **Optional Compose Profiles**:
  - `--profile ollama`: Spins up a containerized Ollama instance for environments without host Ollama.
  - `--profile observability`: Spins up local OTel Collector / Jaeger (and/or self-hosted Langfuse) for turnkey local tracing.

---

## 12. Scalability & Security Risk Analysis

### 12.1 Potential Scalability Bottlenecks & Mitigations
1. **Local Ollama GPU/CPU Contention**:
   - *Risk*: Multiple concurrent research workers saturating a single local Ollama instance, causing timeouts.
   - *Mitigation*: Configurable `WORKER_CONCURRENCY` (default 1–2 for single GPU) and LLM semaphore limits; separate lightweight models for extraction/classification from reasoning models (`ADR-005`).
2. **Large Document Ingestion Spikes**:
   - *Risk*: Batch uploads of large PDFs blocking active research runs.
   - *Mitigation*: Separate Redis queues/worker priorities (`research_queue` vs. `ingestion_queue`) and batched embedding requests.
3. **PostgreSQL `run_events` Growth**:
   - *Risk*: High-frequency token/step logs bloating PostgreSQL.
   - *Mitigation*: Stream fine-grained ephemeral heartbeats via Redis Pub/Sub only, persisting only coarse lifecycle/milestone transitions to `run_events`; attach retention/archival policies for old traces (full LLM token logs live in Langfuse).
4. **Shared Local Volume on Multi-Node Scale-Out**:
   - *Risk*: `LocalVolumeStorage` prevents scaling workers across separate physical hosts.
   - *Mitigation*: Behind `StorageBackend` abstraction (`ADR-007`), swapping to S3/MinIO requires zero changes to `services/` or `rag/`.

### 12.2 Security Issues & Mitigations
1. **Prompt Injection via Uploaded Documents or Web Pages**:
   - *Risk*: Malicious text inside a PDF or scraped webpage instructs an agent to ignore instructions, exfiltrate secrets, or bypass approval.
   - *Mitigation*: CrewAI Flows enforce state transitions (`HITL`, tool scopes) in deterministic Python code rather than LLM discretion; retrieved text is wrapped as untrusted quoted data; tools have no access to env secrets or arbitrary shell execution.
2. **SSRF via External Web Fetch Tool**:
   - *Risk*: Agent tricked into fetching `http://169.254.169.254`, `http://postgres:5432`, or `http://redis:6379`.
   - *Mitigation*: `SafeHTTPClient` (`ADR-006`) blocks all private/loopback/link-local IPs at DNS resolution and across redirects, restricting schemes to `http`/`https`.
3. **Cross-Tenant Data / Vector Leakage (IDOR)**:
   - *Risk*: User A retrieves User B's document chunks or long-term knowledge via Qdrant similarity search.
   - *Mitigation*: Mandatory `workspace_id` / `owner_id` payload filter injected by `VectorStore` repository layer (never passed raw from client) + API ownership checks.
4. **Malicious File Uploads (Path Traversal, Zip Bombs, Oversized Payloads)**:
   - *Risk*: Crafted filenames (`../../etc/passwd`) or huge files exhausting disk/memory.
   - *Mitigation*: Streaming size enforcement, MIME/magic-byte validation, UUID-keyed storage paths, and bounded extraction page/character limits.
5. **JWT Leakage in SSE URLs**:
   - *Risk*: Passing JWTs as `?token=...` logs credentials in proxies and browser history.
   - *Mitigation*: Use `fetch`-based SSE (`@microsoft/fetch-event-source` or custom reader) sending `Authorization: Bearer` header, or short-lived single-use opaque stream tickets.

---

## 13. Architecture Decision Records (ADRs)

All key architectural choices are documented in `specs/decisions/` for explicit review:

| ADR | Title | Key Decision Summary |
| :--- | :--- | :--- |
| [ADR-001](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-001-async-execution-and-sse.md) | Async Execution & SSE | Redis job queue + Worker + Redis Pub/Sub + FastAPI SSE |
| [ADR-002](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-002-flow-checkpointing-and-hitl.md) | Flow Checkpointing & HITL | PostgreSQL-persisted `ResearchFlowState` + optimistic HITL locking |
| [ADR-003](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-003-multi-store-persistence.md) | Multi-Store Persistence | Clear ownership across PostgreSQL, Qdrant, and Redis |
| [ADR-004](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-004-auth-and-rbac.md) | Auth & RBAC | JWT + Argon2 + workspace isolation + optional local dev mode |
| [ADR-005](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-005-ollama-model-routing.md) | Ollama Model Routing | Env-driven per-role model mapping + Pydantic repair retries |
| [ADR-006](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-006-external-tools-and-ssrf-guardrails.md) | External Tools & SSRF Guardrails | Local-first + optional keyed search tools behind `SafeHTTPClient` |
| [ADR-007](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-007-document-storage-and-rag.md) | Document Storage & RAG | `StorageBackend` abstraction (Local/S3) + async Qdrant indexing |
| [ADR-008](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-008-observability-and-deployment.md) | Observability & Deployment | OpenTelemetry + Langfuse correlation + Docker Compose profiles |
