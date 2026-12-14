# API Contracts Specification (REST + SSE v1)

**Document Status:** Draft for Review (Layer 08: FastAPI Backend)  
**API Base Path:** `/api/v1`  
**Last Updated:** 2026-12-14  
**Related Documents:** [layer-08-fastapi-backend.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-08-fastapi-backend.md), [database-schema.md](file:///home/hari/projects/autonomous-ai-researcher/specs/database-schema.md), [layer-07-self-correction-and-hitl.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-07-self-correction-and-hitl.md)

---

## 1. Global Conventions

- **Versioning**: All endpoints are prefixed with `/api/v1`. Breaking changes require `/api/v2`.
- **Content-Type**: `application/json` (except `POST /api/v1/documents` which uses `multipart/form-data`, `GET /api/v1/runs/{session_id}/events` which uses `text/event-stream`, and `GET /api/v1/reports/{report_id}/download` which returns binary/text file streams).
- **Authentication**: `Authorization: Bearer <jwt_access_token>` on all endpoints except `/api/v1/auth/login`, `/api/v1/auth/register` (when open), `/api/v1/auth/refresh`, and `/api/v1/health/*`.
- **Workspace Context**: All workspace-scoped endpoints accept optional `X-Workspace-Id` header (defaults to user's primary workspace) and verify `workspace_members` membership server-side.
- **Pagination Envelope**:
  ```json
  {
    "items": [],
    "total": 42,
    "page": 1,
    "page_size": 20,
    "has_next": true
  }
  ```
- **Standard Error Schema (RFC-7807 `ProblemDetail`)**:
  ```json
  {
    "type": "https://api.research-platform.local/errors/conflict",
    "title": "State Transition Conflict",
    "status": 409,
    "detail": "Session is no longer awaiting_approval (current status: completed).",
    "error_code": "HITL_VERSION_CONFLICT",
    "correlation_id": "req_8f9c2a1b4d3e",
    "errors": null
  }
  ```

---

## 2. Endpoint Inventory & Contracts

### 2.1 Health & Diagnostics
| Method | Path | Auth | Response | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health/live` | Public | `200` `{status: "ok"}` | Liveness probe (process alive) |
| `GET` | `/api/v1/health/ready` | Public | `200` / `503` `ReadinessStatus` | Checks PostgreSQL, Redis, Qdrant, Ollama reachability |

### 2.2 Authentication & User Management
| Method | Path | Auth / Role | Request Schema | Response Schema |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/register` | Public (or Admin-only via `ALLOW_SELF_REGISTRATION`) | `RegisterRequest` (`email`, `full_name`, `password`) | `201` `UserResponse` |
| `POST` | `/api/v1/auth/login` | Public | `LoginRequest` (`email`, `password`) | `200` `TokenPairResponse` (`access_token`, `refresh_token`, `expires_in`, `user`) |
| `POST` | `/api/v1/auth/refresh` | Public (Refresh token) | `RefreshRequest` (`refresh_token`) | `200` `TokenPairResponse` |
| `POST` | `/api/v1/auth/logout` | Authenticated | `RefreshRequest` | `204 No Content` |
| `GET` | `/api/v1/users/me` | Authenticated | — | `200` `UserProfileResponse` (with workspaces) |
| `PATCH` | `/api/v1/users/me` | Authenticated | `UpdateProfileRequest` (`full_name`) | `200` `UserResponse` |
| `GET` | `/api/v1/admin/users` | `admin` | Query: `page`, `page_size`, `role`, `is_active` | `200` `PaginatedResponse[UserResponse]` |
| `PATCH` | `/api/v1/admin/users/{user_id}` | `admin` | `AdminUserUpdateRequest` (`role`, `is_active`) | `200` `UserResponse` |

### 2.3 Document Management (RAG Ingestion)
| Method | Path | Auth / Role | Request | Response |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/documents` | `researcher+` | `multipart/form-data`: `file`, `visibility` (`workspace\|private`), `document_family_id` (opt) | `202` `DocumentResponse` (`status: "uploaded"`, `deduplicated: bool`) |
| `GET` | `/api/v1/documents` | Authenticated | Query: `status`, `search`, `only_latest=true`, `page`, `page_size` | `200` `PaginatedResponse[DocumentResponse]` |
| `GET` | `/api/v1/documents/{document_id}` | Authenticated (owner/workspace) | — | `200` `DocumentResponse` |
| `DELETE` | `/api/v1/documents/{document_id}` | Owner or `admin` | — | `204 No Content` (soft-delete + async Qdrant vector cleanup) |

### 2.4 Research Requests, Sessions, Live Status & HITL
| Method | Path | Auth / Role | Request | Response |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/runs` | `researcher+` | `CreateResearchRunRequest` | `202` `ResearchSessionSummary` (`session_id`, `request_id`, `status: "queued"`) |
| `GET` | `/api/v1/runs` | Authenticated | Query: `status`, `search`, `from_date`, `to_date`, `page`, `page_size` | `200` `PaginatedResponse[ResearchSessionSummary]` |
| `GET` | `/api/v1/runs/{session_id}` | Authenticated (workspace) | — | `200` `ResearchSessionDetail` (plan, progress, scorecard, citations, draft/report, approvals) |
| `GET` | `/api/v1/runs/{session_id}/events` | Authenticated (workspace) | Header `Last-Event-ID` or Query `after_seq` | `200 text/event-stream` (`RunEvent` SSE stream) |
| `GET` | `/api/v1/runs/{session_id}/timeline` | Authenticated (workspace) | — | `200` `ExecutionTimelineResponse` (`agent_executions`, `task_executions`, `run_events`) |
| `POST` | `/api/v1/runs/{session_id}/decision` | `reviewer` / `admin` (or owner if `ALLOW_SELF_APPROVAL`) | `HITLDecisionRequest` (`gate_type`, `decision`, `rejection_mode`, `feedback`, `edited_plan`, `expected_version`) | `200` `ResearchSessionSummary` (or `409 Conflict`) |
| `POST` | `/api/v1/runs/{session_id}/cancel` | Owner or `admin` | — | `200` `ResearchSessionSummary` |
| `POST` | `/api/v1/runs/{session_id}/retry` | Owner or `admin` | — | `202` `ResearchSessionSummary` (resumes failed run from last valid checkpoint) |

#### Key Payload Contracts
- **`CreateResearchRunRequest`**:
  ```json
  {
    "title": "Q4 Local LLM Orchestration Benchmark",
    "prompt": "Compare CrewAI Flows vs LangGraph for local Ollama multi-agent pipelines...",
    "execution_mode": "supervised",
    "research_depth": "standard",
    "attached_document_ids": ["8b8f5c70-2e31-4f4c-9f21-3d9a81f0a112"],
    "allow_external_search": true,
    "allow_workspace_rag_fallback": true
  }
  ```
- **`HITLDecisionRequest`**:
  ```json
  {
    "gate_type": "report_approval",
    "decision": "rejected",
    "rejection_mode": "request_revision",
    "feedback": "Section 3 lacks citations for latency numbers; re-verify against attached PDF.",
    "expected_version": 4
  }
  ```
- **SSE `RunEvent` Frame**:
  ```text
  id: 17
  event: agent_progress
  data: {"seq":17,"session_id":"...","stage":"researching","crew":"research_crew","agent":"web_search_agent","message":"Fetched 4 sources from arXiv","timestamp":"2026-12-14T17:30:02Z"}
  ```

### 2.5 Reports & Downloads
| Method | Path | Auth / Role | Query / Request | Response |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/reports/{report_id}` | Authenticated (workspace) | — | `200` `ResearchReportResponse` (structured JSON + Markdown + citations + approval status) |
| `GET` | `/api/v1/reports/{report_id}/download` | Authenticated (workspace) | `?format=markdown\|json\|pdf\|docx` | `200` binary/text stream with `Content-Disposition: attachment` (`403` if `rejected` or unapproved when `REQUIRE_APPROVAL_FOR_EXPORT=true`) |

### 2.6 Long-Term Knowledge Explorer
| Method | Path | Auth / Role | Query / Request | Response |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/knowledge` | Authenticated (workspace) | `query`, `topic`, `status=active`, `page`, `page_size` | `200` `PaginatedResponse[KnowledgeEntryResponse]` |
| `PATCH` | `/api/v1/knowledge/{knowledge_id}` | `reviewer` / `admin` | `UpdateKnowledgeRequest` (`claim_text`, `topic`, `status`) | `200` `KnowledgeEntryResponse` (syncs PostgreSQL + Qdrant) |
| `DELETE` | `/api/v1/knowledge/{knowledge_id}` | `reviewer` / `admin` | — | `204 No Content` (soft-delete + Qdrant delete) |

### 2.7 Settings & System Configuration
| Method | Path | Auth / Role | Request | Response |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/settings/runtime` | Authenticated (`admin` sees full config; others safe summary) | — | `200` `RuntimeConfigSummary` (active model names, thresholds, limits—secrets NEVER returned) |
| `PATCH` | `/api/v1/settings/thresholds` | `admin` | `ThresholdOverrideRequest` | `200` `RuntimeConfigSummary` |
