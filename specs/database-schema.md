# Database & Memory Architecture Specification

**Document Status:** Draft for Review (Layer 04: Database & Memory Design)  
**Last Updated:** 2026-12-14  
**Related Documents:** [layer-01-project-foundation.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-01-project-foundation.md), [architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture.md), [layer-03-multi-agent-architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-03-multi-agent-architecture.md), [progress.md](file:///home/hari/projects/autonomous-ai-researcher/progress.md)

> **API Verification Note:** CrewAI memory APIs referenced in this specification (`ShortTermMemory`, `LongTermMemory`, `EntityMemory`, `ContextualMemory`, unified `Memory`, `CREWAI_STORAGE_DIR`, and `embedder` Ollama configuration) reflect current official CrewAI documentation (`docs.crewai.com`), as `crewai` is not yet installed locally. No `.py` SQLAlchemy model files have been created.

---

## 1. Storage Plane Responsibilities (Zero-Duplication Principle)

| Plane | Engine | Authoritative Responsibility | Strictly Excluded From |
| :--- | :--- | :--- | :--- |
| **Transactional & Audit Store** | **PostgreSQL 16** | Users, workspaces, research requests, research sessions, Flow checkpoints, agent/task execution history, documents metadata, citations, evaluation results, approval history, final reports, canonical long-term knowledge governance. | High-dimensional vector similarity math; ephemeral high-frequency heartbeats; raw binary document blobs. |
| **Semantic Vector Store** | **Qdrant** | Dense embeddings + filterable retrieval payloads for `document_chunks` and verified `knowledge_entries`. | Transactional locking, user authentication, HITL workflow state, canonical ownership/audit truth. |
| **Coordination & Cache** | **Redis 7** | Background job queues, distributed run locks, temporary workflow status snapshots, Pub/Sub event fan-out, rate-limit counters, short-TTL query caches. | Authoritative durable Flow state, permanent audit logs, primary long-term knowledge. |
| **CrewAI Working Memory** | **CrewAI Memory** | Ephemeral **intra-session** Short-Term, Entity, and Contextual memory during an active Crew/Flow execution (using Ollama embedder). | Cross-tenant persistence or unverified auto-writes into global institutional long-term knowledge. |

---

## 2. Entity-Relationship Diagram (PostgreSQL)

```mermaid
erDiagram
    USERS ||--o{ WORKSPACE_MEMBERS : "belongs to"
    WORKSPACES ||--o{ WORKSPACE_MEMBERS : "has"
    USERS ||--o{ RESEARCH_REQUESTS : "submits"
    WORKSPACES ||--o{ RESEARCH_REQUESTS : "owns"
    WORKSPACES ||--o{ DOCUMENTS : "stores"
    USERS ||--o{ DOCUMENTS : "uploads"

    RESEARCH_REQUESTS ||--o{ RESEARCH_SESSIONS : "spawns"
    RESEARCH_REQUESTS }o--o{ DOCUMENTS : "attaches (request_documents)"
    RESEARCH_SESSIONS ||--o| FLOW_CHECKPOINTS : "persists state"
    RESEARCH_SESSIONS ||--o{ AGENT_EXECUTIONS : "runs"
    AGENT_EXECUTIONS ||--o{ TASK_EXECUTIONS : "executes"
    RESEARCH_SESSIONS ||--o{ EVALUATION_RESULTS : "scored by"
    RESEARCH_SESSIONS ||--o{ RESEARCH_REPORTS : "produces"
    RESEARCH_REPORTS ||--o{ APPROVAL_HISTORY : "reviewed in"
    USERS ||--o{ APPROVAL_HISTORY : "decides"
    RESEARCH_SESSIONS ||--o{ SOURCE_CITATIONS : "captures"
    WORKSPACES ||--o{ KNOWLEDGE_ENTRIES : "curates"
    RESEARCH_SESSIONS ||--o{ KNOWLEDGE_ENTRIES : "originates"

    USERS {
        uuid id PK
        string email UK
        string password_hash
        string role
        boolean is_active
        timestamptz created_at
    }

    WORKSPACES {
        uuid id PK
        string name
        string slug UK
        uuid owner_id FK
        timestamptz created_at
    }

    RESEARCH_REQUESTS {
        uuid id PK
        uuid workspace_id FK
        uuid user_id FK
        string title
        text prompt
        string execution_mode
        string research_depth
        string status
        timestamptz created_at
    }

    RESEARCH_SESSIONS {
        uuid id PK
        uuid request_id FK
        uuid workspace_id FK
        int attempt_number
        string status
        string current_stage
        jsonb research_plan_json
        int self_correction_count
        int human_revision_count
        int version
        timestamptz started_at
        timestamptz completed_at
    }

    FLOW_CHECKPOINTS {
        uuid id PK
        uuid session_id FK
        string method_name
        int schema_version
        jsonb state_payload
        timestamptz updated_at
    }

    AGENT_EXECUTIONS {
        uuid id PK
        uuid session_id FK
        string crew_name
        string agent_name
        string llm_model
        string status
        int iteration_count
        int duration_ms
        string langfuse_span_id
        timestamptz started_at
        timestamptz finished_at
    }

    TASK_EXECUTIONS {
        uuid id PK
        uuid agent_execution_id FK
        uuid session_id FK
        string task_name
        string status
        int retry_count
        jsonb tool_calls_json
        jsonb output_summary_json
        text error_message
        timestamptz started_at
        timestamptz finished_at
    }

    DOCUMENTS {
        uuid id PK
        uuid workspace_id FK
        uuid uploaded_by FK
        string filename
        string mime_type
        string sha256_hash
        string storage_key
        bigint file_size_bytes
        string status
        int chunk_count
        timestamptz created_at
    }

    RESEARCH_REPORTS {
        uuid id PK
        uuid session_id FK
        uuid workspace_id FK
        int report_version
        string title
        text executive_summary
        jsonb structured_payload
        text markdown_content
        string approval_status
        int version
        timestamptz created_at
    }

    APPROVAL_HISTORY {
        uuid id PK
        uuid report_id FK
        uuid session_id FK
        uuid reviewer_id FK
        string gate_type
        string decision
        text feedback
        timestamptz decided_at
    }

    EVALUATION_RESULTS {
        uuid id PK
        uuid session_id FK
        int iteration_number
        float grounding_score
        float completeness_score
        float consistency_score
        float overall_score
        boolean passed
        jsonb fact_check_summary
        text revision_instructions
        timestamptz evaluated_at
    }

    SOURCE_CITATIONS {
        uuid id PK
        uuid session_id FK
        string citation_code
        string source_type
        uuid document_id FK
        uuid knowledge_id FK
        text external_url
        string title
        text excerpt
        jsonb location_meta
        timestamptz retrieved_at
    }

    KNOWLEDGE_ENTRIES {
        uuid id PK
        uuid workspace_id FK
        uuid source_session_id FK
        string topic
        text claim_text
        float confidence_score
        string status
        string qdrant_point_id
        jsonb provenance_json
        timestamptz verified_at
        timestamptz deleted_at
    }
```

---

## 3. Database Schema Specification

### 3.1 PostgreSQL Tables

1. **`users`**
   - `id` (`UUID`, PK, default `gen_random_uuid()`)
   - `email` (`VARCHAR(255)`, NOT NULL, UNIQUE)
   - `full_name` (`VARCHAR(150)`, NOT NULL)
   - `password_hash` (`VARCHAR(255)`, NOT NULL — Argon2id)
   - `role` (`VARCHAR(32)`, NOT NULL, CHECK `IN ('researcher', 'reviewer', 'admin')`, default `'researcher'`)
   - `is_active` (`BOOLEAN`, NOT NULL, default `TRUE`)
   - `created_at`, `updated_at` (`TIMESTAMPTZ`, NOT NULL, server default `now()`)

2. **`workspaces`** & **`workspace_members`**
   - `workspaces`: `id` (`UUID` PK), `name` (`VARCHAR(120)`), `slug` (`VARCHAR(120)` UNIQUE), `owner_id` (`UUID` FK -> `users.id`), `created_at`, `updated_at`.
   - `workspace_members`: Composite PK (`workspace_id`, `user_id`), `workspace_role` (`VARCHAR(32)` CHECK `IN ('owner', 'editor', 'reviewer', 'viewer')`), `joined_at` (`TIMESTAMPTZ`).

3. **`documents`** & **`request_documents`**
   - `documents`: `id` (`UUID` PK), `workspace_id` (`UUID` FK -> `workspaces.id`), `uploaded_by` (`UUID` FK -> `users.id`), `filename` (`VARCHAR(255)`), `mime_type` (`VARCHAR(127)`), `sha256_hash` (`CHAR(64)`), `storage_key` (`VARCHAR(512)` UNIQUE), `file_size_bytes` (`BIGINT` CHECK `> 0`), `status` (`VARCHAR(32)` CHECK `IN ('uploaded', 'processing', 'indexed', 'failed')`), `chunk_count` (`INTEGER` default `0`), `error_message` (`TEXT` nullable), `deleted_at` (`TIMESTAMPTZ` nullable), `created_at`, `updated_at`.
   - `request_documents`: Composite PK (`request_id`, `document_id`) linking `research_requests` to attached `documents`.

4. **`research_requests`**
   - `id` (`UUID` PK), `workspace_id` (`UUID` FK -> `workspaces.id`), `user_id` (`UUID` FK -> `users.id`)
   - `title` (`VARCHAR(255)`, NOT NULL), `prompt` (`TEXT`, NOT NULL)
   - `execution_mode` (`VARCHAR(24)` CHECK `IN ('autonomous', 'supervised')`, default `'supervised'`)
   - `research_depth` (`VARCHAR(24)` CHECK `IN ('standard', 'deep')`, default `'standard'`)
   - `constraints_json` (`JSONB`, NOT NULL, default `'{}'`)
   - `status` (`VARCHAR(32)` CHECK `IN ('queued', 'active', 'awaiting_approval', 'completed', 'rejected', 'failed', 'cancelled')`)
   - `created_at`, `updated_at`.

5. **`research_sessions`** *(Represents each execution attempt of a `research_request`, separating user request intent from Flow runtime execution & retries)*
   - `id` (`UUID` PK — serves as `run_id` / CrewAI Flow `id`), `request_id` (`UUID` FK -> `research_requests.id`), `workspace_id` (`UUID` FK -> `workspaces.id`)
   - `attempt_number` (`INTEGER`, NOT NULL, default `1`)
   - `status` (`VARCHAR(32)` CHECK `IN ('queued', 'planning', 'researching', 'analyzing', 'synthesizing', 'evaluating', 'self_correcting', 'awaiting_approval', 'finalizing', 'completed', 'rejected', 'failed', 'cancelled')`)
   - `current_stage` (`VARCHAR(64)`), `research_plan_json` (`JSONB` nullable)
   - `self_correction_count` (`INTEGER`, NOT NULL, default `0`), `human_revision_count` (`INTEGER`, NOT NULL, default `0`)
   - `trace_id` (`VARCHAR(64)` nullable — OTel trace ID), `langfuse_trace_id` (`VARCHAR(128)` nullable)
   - `error_summary` (`TEXT` nullable)
   - `version` (`INTEGER`, NOT NULL, default `1` — optimistic concurrency control for HITL)
   - `started_at`, `completed_at`, `created_at`, `updated_at`.

6. **`flow_checkpoints`** *(Backed by `PostgresFlowPersistence`)*
   - `id` (`UUID` PK), `session_id` (`UUID` FK -> `research_sessions.id`, UNIQUE)
   - `method_name` (`VARCHAR(128)`, NOT NULL), `schema_version` (`INTEGER`, NOT NULL, default `1`)
   - `state_payload` (`JSONB`, NOT NULL — serialized `ResearchFlowState`)
   - `updated_at` (`TIMESTAMPTZ`).

7. **`agent_executions`** & **`task_executions`**
   - `agent_executions`: `id` (`UUID` PK), `session_id` (`UUID` FK -> `research_sessions.id`), `crew_name` (`VARCHAR(64)`), `agent_name` (`VARCHAR(64)`), `llm_model` (`VARCHAR(128)`), `status` (`VARCHAR(24)` CHECK `IN ('running', 'completed', 'failed', 'timed_out')`), `iteration_count` (`INTEGER` default `0`), `token_usage_json` (`JSONB` default `'{}'`), `duration_ms` (`INTEGER` nullable), `langfuse_span_id` (`VARCHAR(128)` nullable), `started_at`, `finished_at`.
   - `task_executions`: `id` (`UUID` PK), `agent_execution_id` (`UUID` FK -> `agent_executions.id`), `session_id` (`UUID` FK -> `research_sessions.id`), `task_name` (`VARCHAR(128)`), `status` (`VARCHAR(24)` CHECK `IN ('pending', 'running', 'completed', 'failed')`), `retry_count` (`INTEGER` default `0`), `tool_calls_json` (`JSONB` default `'[]'`), `output_summary_json` (`JSONB` default `'{}'`), `error_message` (`TEXT` nullable), `started_at`, `finished_at`.

8. **`evaluation_results`**
   - `id` (`UUID` PK), `session_id` (`UUID` FK -> `research_sessions.id`), `iteration_number` (`INTEGER`, NOT NULL)
   - `grounding_score`, `completeness_score`, `consistency_score`, `overall_score` (`NUMERIC(4,3)` CHECK `>= 0 AND <= 1`)
   - `passed` (`BOOLEAN`, NOT NULL)
   - `fact_check_summary` (`JSONB`, NOT NULL — counts & claim verdicts)
   - `revision_instructions` (`TEXT` nullable)
   - `evaluated_at` (`TIMESTAMPTZ`).

9. **`research_reports`**
   - `id` (`UUID` PK), `session_id` (`UUID` FK -> `research_sessions.id`), `workspace_id` (`UUID` FK -> `workspaces.id`)
   - `report_version` (`INTEGER`, NOT NULL, default `1`)
   - `title` (`VARCHAR(500)`, NOT NULL), `executive_summary` (`TEXT`, NOT NULL)
   - `structured_payload` (`JSONB`, NOT NULL — `StructuredResearchReport`)
   - `markdown_content` (`TEXT`, NOT NULL)
   - `approval_status` (`VARCHAR(24)` CHECK `IN ('draft', 'pending_approval', 'approved', 'rejected')`)
   - `version` (`INTEGER`, NOT NULL, default `1`)
   - `created_at`, `updated_at`.

10. **`approval_history`**
    - `id` (`UUID` PK), `report_id` (`UUID` FK -> `research_reports.id` nullable for plan gates), `session_id` (`UUID` FK -> `research_sessions.id`), `reviewer_id` (`UUID` FK -> `users.id`)
    - `gate_type` (`VARCHAR(32)` CHECK `IN ('plan_approval', 'report_approval')`)
    - `decision` (`VARCHAR(24)` CHECK `IN ('approved', 'rejected')`)
    - `feedback` (`TEXT` nullable)
    - `decided_at` (`TIMESTAMPTZ`, NOT NULL).

11. **`source_citations`** & **`knowledge_entries`** & **`run_events`**
    - `source_citations`: `id` (`UUID` PK), `session_id` (`UUID` FK), `citation_code` (`VARCHAR(16)`), `source_type` (`VARCHAR(24)` CHECK `IN ('web', 'document', 'knowledge')`), `document_id` (`UUID` FK nullable), `knowledge_id` (`UUID` FK nullable), `external_url` (`TEXT` nullable), `title` (`VARCHAR(500)`), `excerpt` (`TEXT`), `location_meta` (`JSONB`), `retrieved_at`.
    - `knowledge_entries`: `id` (`UUID` PK), `workspace_id` (`UUID` FK), `source_session_id` (`UUID` FK nullable), `topic` (`VARCHAR(255)`), `claim_text` (`TEXT`), `confidence_score` (`NUMERIC(4,3)`), `status` (`VARCHAR(24)` CHECK `IN ('active', 'superseded', 'archived')`), `qdrant_point_id` (`UUID` UNIQUE), `provenance_json` (`JSONB`), `verified_at`, `deleted_at` (`TIMESTAMPTZ` nullable).
    - `run_events`: `id` (`BIGINT` PK identity), `session_id` (`UUID` FK), `seq` (`INTEGER` NOT NULL), `event_type` (`VARCHAR(64)`), `payload_json` (`JSONB`), `created_at`.

---

### 3.2 Qdrant Vector Collections

Vectors use cosine distance (`Distance.COSINE`), dimension dynamically matched to `OLLAMA_EMBEDDING_MODEL` (e.g., `768` for `nomic-embed-text` or `1024` for `mxbai-embed-large`, validated at startup).

1. **Collection `document_chunks`**:
   - **Point ID**: Deterministic UUIDv5 (`namespace`, `f"{document_id}:{chunk_index}"`) for idempotent re-indexing.
   - **Payload Schema**:
     - `workspace_id` (`keyword`, indexed)
     - `document_id` (`keyword`, indexed)
     - `chunk_index` (`integer`)
     - `page_number` (`integer`, nullable)
     - `section_heading` (`text`, nullable)
     - `source_title` (`keyword`)
     - `content_hash` (`keyword`)
     - `text` (`text` — verbatim chunk excerpt for RAG hydration)
     - `retrieval_meta` (`object`: `token_count`, `char_start`, `char_end`, `ingested_at`)

2. **Collection `knowledge_entries`**:
   - **Point ID**: Matches `knowledge_entries.qdrant_point_id` in PostgreSQL.
   - **Payload Schema**:
     - `workspace_id` (`keyword`, indexed)
     - `knowledge_id` (`keyword`, indexed)
     - `source_session_id` (`keyword`, indexed)
     - `topic` (`keyword`, indexed)
     - `status` (`keyword`, indexed — `'active'`, `'superseded'`, `'archived'`)
     - `confidence_score` (`float`)
     - `claim_text` (`text`)
     - `source_refs` (`list[string]` — citation URLs / document IDs)
     - `verified_at` (`datetime` / ISO string)

---

### 3.3 Redis Keyspace Architecture

| Concern | Key Pattern | Data Type & TTL | Purpose |
| :--- | :--- | :--- | :--- |
| **Background Queues** | `queue:research`, `queue:ingestion`, `queue:dlq` | List / Stream (No TTL) | Worker job dispatch & failed job dead-lettering |
| **Task Status Snapshot** | `status:session:{session_id}` | Hash (`TTL: 24h`) | Ultra-fast live status read cache (`stage`, `active_agent`, `progress_pct`) |
| **Distributed Run Lock** | `lock:session:{session_id}` | String + Token (`TTL: 120s`, renewed heartbeat) | Prevents concurrent workers executing the same session |
| **Live Event Pub/Sub** | `run:events:{session_id}` | Pub/Sub Channel | Streams real-time agent/tool/HITL events to FastAPI SSE connections |
| **Tool & API Cache** | `cache:search:{sha256_query}`, `cache:rag:{workspace_id}:{hash}` | String/JSON (`TTL: 15m–6h`) | Avoids redundant external web/embedding calls across retries |
| **Rate Limiters** | `rl:domain:{domain}`, `rl:user:{user_id}` | Counter (`TTL: 60s`) | Protects external hosts & API endpoints from bursts |
| **Temp Workflow Buffer** | `wf:scratch:{session_id}` | Hash (`TTL: 12h`) | Ephemeral intermediate tool observations prior to checkpoint commit |

---

## 4. SQLAlchemy Models Design (No Code Implementation Yet)

- **ORM Style**: SQLAlchemy 2.0 async declarative (`AsyncAttrs`, `DeclarativeBase`) using `Mapped[...]` and `mapped_column(...)` type annotations.
- **Shared Mixins**:
  - `UUIDPrimaryKeyMixin`: `id: Mapped[uuid.UUID]`
  - `TimestampMixin`: `created_at` & `updated_at` (`DateTime(timezone=True)`, `server_default=func.now()`)
  - `WorkspaceScopedMixin`: `workspace_id: Mapped[uuid.UUID]` FK with `index=True`
  - `SoftDeleteMixin` (on `Document`, `KnowledgeEntry`): `deleted_at: Mapped[datetime | None]`
- **Naming Convention on `MetaData`**: Deterministic constraint naming (`ix_`, `uq_`, `ck_`, `fk_`, `pk_`) so Alembic auto-generates clean, reversible migrations without unnamed constraint conflicts.
- **Model-to-Schema Separation**: SQLAlchemy ORM models remain strictly inside `app/db/models/` and are never returned directly from FastAPI routes; repositories map ORM entities to Pydantic v2 DTOs (`app/schemas/`).

---

## 5. Relationships, Constraints & Concurrency Controls

- **Cascading & Referential Integrity**:
  - Deleting a `workspace` cascades (`ON DELETE CASCADE`) to `workspace_members`, `documents`, `research_requests`, `knowledge_entries`.
  - Deleting a `document` sets `source_citations.document_id` to `ON DELETE SET NULL` so historical reports preserve cached `excerpt` + `title` snapshots without breaking audit history.
  - `flow_checkpoints.session_id` has `UNIQUE` constraint (`1:1` with active session state).
  - `request_documents` uses composite PK `(request_id, document_id)` preventing duplicate attachments.
- **Optimistic Locking**:
  - `research_sessions.version` and `research_reports.version` increment atomically on HITL state transitions (`UPDATE ... SET status=..., version=version+1 WHERE id=:id AND status='awaiting_approval' AND version=:expected`), guaranteeing `409 Conflict` on double-approval race conditions.
- **Domain `CHECK` Constraints**:
  - Enforce valid enums (`status`, `role`, `decision`, `gate_type`, score bounds `0.0 <= score <= 1.0`, `file_size_bytes > 0`) at database level in addition to Pydantic.

---

## 6. Indexing Strategy

### 6.1 PostgreSQL Indexes
- **History & Filtering**:
  - `ix_research_requests_workspace_status_created` on `(workspace_id, status, created_at DESC)` — powers Research History view (`UC-08`).
  - `ix_research_sessions_request_attempt` on `(request_id, attempt_number DESC)`.
- **Documents & Deduplication**:
  - `ix_documents_workspace_hash_active` partial index on `(workspace_id, sha256_hash) WHERE deleted_at IS NULL` — fast duplicate upload detection.
- **Execution & Audit Lookups**:
  - `ix_agent_executions_session_started` on `(session_id, started_at)`.
  - `ix_task_executions_agent_started` on `(agent_execution_id, started_at)`.
  - `ix_run_events_session_seq` unique index on `(session_id, seq)` — fast SSE reconnect replay.
- **Knowledge & JSONB Search**:
  - `ix_knowledge_entries_workspace_status` partial index on `(workspace_id, topic) WHERE status = 'active' AND deleted_at IS NULL`.
  - GIN indexes (`postgresql_using="gin"`) on `research_reports.structured_payload` and `knowledge_entries.provenance_json` (only where structured filtering is needed, avoiding unnecessary write amplification on `flow_checkpoints`).

### 6.2 Qdrant Indexing
- **Payload Keyword Indexes**: Create explicit payload indexes on `workspace_id`, `document_id`, `knowledge_id`, `status`, and `topic` to prevent full-collection scans during tenant-filtered HNSW search.
- **HNSW Tuning**: `m=16`, `ef_construct=128`, `on_disk=False` for active collections (configurable `on_disk_payload=True` for large document corpora).

---

## 7. Migration Strategy (Alembic)

1. **Tooling**: Alembic configured with async PostgreSQL driver (`asyncpg`) or sync migration runner (`psycopg`) sharing the single `Base.metadata`.
2. **Naming Conventions**: Global SQLAlchemy `MetaData(naming_convention=...)` ensures every FK/unique/check constraint has deterministic names for clean `downgrade()`.
3. **Zero-Downtime / Expand-and-Contract Discipline**:
   - Schema changes ship in backward-compatible steps: add nullable columns / new tables -> deploy application code writing both -> backfill -> enforce `NOT NULL` / drop obsolete columns in subsequent migration.
   - `flow_checkpoints.schema_version` allows backward-compatible Pydantic state upcasters when `ResearchFlowState` evolves.
4. **Execution Gate**: Migrations run as an explicit pre-start step (`alembic upgrade head`) in Docker Compose before `api` and `worker` begin serving traffic.

---

## 8. CrewAI Memory vs. Application Persistence Interaction

This defines the exact boundary preventing duplication, stale truth, and cross-tenant leaks:

```mermaid
flowchart LR
    subgraph CrewMem["CrewAI Memory (Session-Scoped Only)"]
        STM["ShortTermMemory (Ollama Embeddings, session_id scoped)"]
        EM["EntityMemory (Session Entities & Relations)"]
        CM["ContextualMemory (Prompt Assembler)"]
    end

    subgraph AppStores["Application Persistence (Authoritative & Multi-Tenant)"]
        QD["Qdrant: document_chunks & knowledge_entries"]
        PG["PostgreSQL: Sessions, Checkpoints, Citations, Knowledge"]
        RD["Redis: Ephemeral Status, Locks & Cache"]
    end

    STM --> CM
    EM --> CM
    QD -->|"Read-only workspace-filtered tools"| CM
    CM -->|"Injects bounded context into Agent Prompts"| Agent["CrewAI Agents"]
    Agent -->|"Outputs structured artifacts"| Flow["Master Flow"]
    Flow -->|"Checkpoints & Audit History"| PG
    Flow -->|"Commits ONLY after QA / HITL Approval"| Kvc["KnowledgeService"]
    Kvc -->|"Transactional metadata + Qdrant sync"| PG
    Kvc -->|"Upsert verified vectors"| QD
```

### Interaction Rules (Zero Duplication)
1. **Short-Term Memory**: Isolated strictly per `session_id` under `{CREWAI_STORAGE_DIR}/{workspace_id}/{session_id}/` (or session-partitioned collection) configured with Ollama's embedding provider (`provider="ollama"`). Stores transient task-to-task observations during a single run and is purged after session completion/retention window. **Never** mirrored into PostgreSQL.
2. **Entity Memory**: Tracks entities (`name`, `type`, `description`, `relationships`) encountered *within* the active session so `Research`, `Analysis`, and `Knowledge` Crews refer consistently to discovered concepts. Ephemeral per session; permanent canonical facts go to PostgreSQL/Qdrant `knowledge_entries` only via `KnowledgeService`.
3. **Long-Term Memory (CrewAI vs. App)**:
   - **Rule**: CrewAI's default global `LTMSQLiteStorage` is **disabled / NOT shared across workspaces** so unverified intermediate outputs never leak into future runs or other users' sessions.
   - Instead, long-term recall flows through **Application Long-Term Knowledge** (`LongTermKnowledgeSearchTool` querying Qdrant `knowledge_entries` filtered by `workspace_id` + `status='active'`), while long-term writes occur **exclusively** via `KnowledgeService.commit_verified_knowledge()` after Quality Assurance and HITL approval (`AC-07`).
4. **Contextual Memory**: Combines in-session `ShortTermMemory` + `EntityMemory` with read-only application RAG/knowledge retrieval results to populate agent prompt context cleanly within token budgets.

---

## 9. Memory Retrieval Strategy

1. **Tiered Retrieval Order (Pre-Research & During Research)**:
   - **Tier 1 (Session Working Context)**: CrewAI `ContextualMemory` (Short-Term + Entity) resolves facts already gathered earlier in the active session (`0` external calls).
   - **Tier 2 (Attached Document RAG)**: Qdrant `document_chunks` filtered by `workspace_id == X AND document_id IN attached_docs` (score threshold >= `0.35`, top-K `8–12` chunks, adjacent chunk expansion +/-1 for context continuity).
   - **Tier 3 (Institutional Long-Term Knowledge)**: Qdrant `knowledge_entries` filtered by `workspace_id == X AND status == 'active'` (score threshold >= `0.55`, top-K `5–8` verified claims), ranked by composite score `(0.75 * cosine_similarity + 0.15 * confidence_score + 0.10 * recency_decay)`.
   - **Tier 4 (External Web / APIs)**: Invoked only for gaps not answered by Tiers 1–3 or when plan requires live freshness.
2. **Provenance Hydration**: Every retrieved Qdrant point carries canonical `document_id` / `knowledge_id`; citations hydrate title and permissions from PostgreSQL before entering reports.

---

## 10. Data Isolation Between Users & Workspaces

1. **Tenant Key Everywhere**: Every domain table (`documents`, `research_requests`, `research_sessions`, `research_reports`, `knowledge_entries`) includes `workspace_id` (and `user_id`/`owner_id`).
2. **Repository-Enforced Filtering**: Repository methods require `workspace_id` as a mandatory parameter (derived strictly from authenticated JWT user/workspace membership, never trusted from request body alone).
3. **Mandatory Qdrant Payload Filters**: `VectorStore` adapter wraps `qdrant_client.query_points` so every query **unconditionally** injects `FieldCondition(key="workspace_id", match=MatchValue(value=workspace_id))`. Queries without a valid `workspace_id` raise `SecurityError`.
4. **Redis Namespace Isolation**: Keys use explicit `workspace_id` / `session_id` segments; SSE subscription endpoints verify session ownership in PostgreSQL before subscribing to `run:events:{session_id}`.
5. **CrewAI Memory Partitioning**: `CREWAI_STORAGE_DIR` / memory scopes are partitioned per `{workspace_id}/{session_id}` and purged on session cleanup—guaranteeing zero cross-user leakage through local SQLite/Chroma caches.

---

## 11. Data Retention Strategy

| Store / Artifact | Retention Policy | Cleanup / Archival Mechanism |
| :--- | :--- | :--- |
| **PostgreSQL Core Records** (`requests`, `reports`, `approvals`, `citations`) | Retained indefinitely (or configurable `RETENTION_DAYS`, e.g., 365+ days) | Soft-delete (`deleted_at`) for user deletions; scheduled purge after grace period |
| **PostgreSQL `run_events` & `task_executions`** | 90 days active (configurable) | Scheduled cleanup job archives/prunes verbose step logs while keeping `research_reports` and `approval_history` intact |
| **PostgreSQL `flow_checkpoints`** | Kept while active/awaiting HITL; pruned 30 days after terminal status | Background sweeper clears large `state_payload` blobs once report is finalized |
| **Qdrant `document_chunks`** | Lifecycle tied to `documents` | Soft-deleted docs filtered immediately; background worker deletes Qdrant points + raw storage object |
| **Qdrant `knowledge_entries`** | Retained until `superseded`/`archived` | Superseded entries kept in PG history; removed/filtered from active Qdrant search |
| **Redis Keys** | Ephemeral (`60s`–`24h` TTL) | Automatic Redis TTL eviction |
| **CrewAI Session Memory** | Session lifetime + 24h debug grace | Worker cleanup hook removes `{CREWAI_STORAGE_DIR}/{workspace_id}/{session_id}` |

---

## 12. Backup and Recovery Strategy

1. **PostgreSQL (Primary RPO <= 15 min / Daily Snapshots)**:
   - Automated daily logical backups (`pg_dump --format=custom`) + continuous WAL archiving (PITR in production deployments).
   - Periodic restore drill into an isolated staging DB running `alembic current` verification.
2. **Qdrant (Point-in-Time Collection Snapshots)**:
   - Automated Qdrant collection snapshots (`POST /collections/{name}/snapshots`) stored alongside DB backups.
   - **Rebuild Guarantee**: Because raw uploaded files (`StorageBackend`) and canonical `knowledge_entries` (PostgreSQL) are preserved independently, both Qdrant collections can be deterministically re-embedded and rebuilt if vector indices are lost.
3. **Redis (Non-Authoritative Recovery)**:
   - Enable `appendonly yes` (AOF `everysec`) for queue continuity across container restarts; if Redis data is completely lost, an application startup reconciliation job scans PostgreSQL for `status IN ('queued', 'planning', 'researching', ...)` without active locks and safely re-enqueues or recovers from `flow_checkpoints`.
4. **Cross-Store Consistency Reconciliation**:
   - Scheduled reconciliation task detects: (a) PostgreSQL `documents` stuck in `processing` -> re-queues/fails cleanly; (b) `knowledge_entries` missing `qdrant_point_id` sync -> replays Qdrant upsert; (c) orphaned Qdrant points whose PostgreSQL parent was hard-deleted -> purges orphan vectors.
