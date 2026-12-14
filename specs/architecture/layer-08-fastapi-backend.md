# Layer 08: FastAPI Backend

**Layer:** Layer 08 — FastAPI Backend  
**Status:** Draft for Review  
**Last Updated:** 2026-12-14  
**Canonical Artifacts:** [specs/api-contracts.md](file:///home/hari/projects/autonomous-ai-researcher/specs/api-contracts.md), [specs/technical-design.md](file:///home/hari/projects/autonomous-ai-researcher/specs/technical-design.md)

> **Implementation Boundary:** No Python source code is implemented until Layer 08 is approved.

---

## 1. REST API Architecture & Versioning

- **Framework**: FastAPI (async ASGI via Uvicorn) with strict Pydantic v2 request/response DTOs and auto-generated OpenAPI 3.1 schema (`/api/v1/openapi.json`, disabled or auth-protected in production if `EXPOSE_DOCS=false`).
- **API Versioning**: URI prefix `/api/v1` mounted on an `APIRouter(prefix="/api/v1")`. Future breaking contract changes introduce `/api/v2` while keeping `/api/v1` supported with `Deprecation` and `Sunset` headers.
- **Clean Layering**:
  - `api/v1/*.py` (Thin HTTP controllers: parse inputs, enforce auth/RBAC dependencies, call `services/`, return DTOs).
  - `services/*.py` (Transaction boundaries, business invariants, Redis enqueue, event publishing).
  - `db/repositories/*.py` (SQLAlchemy 2.0 async queries scoped by `workspace_id`).

Full endpoint inventory and JSON schemas are specified in [specs/api-contracts.md](file:///home/hari/projects/autonomous-ai-researcher/specs/api-contracts.md).

---

## 2. Authentication Middleware & RBAC Dependency Injection

### 2.1 Authentication Flow
1. Passwords hashed with **Argon2id** (`pwdlib` / `argon2-cffi`).
2. `POST /api/v1/auth/login` returns short-lived JWT access token (`15–30 min`, `HS256`/`RS256` with `sub`, `role`, `jti`, `exp`) and rotated refresh token (stored SHA-256 hashed in DB/Redis for revocation).
3. FastAPI dependency `get_current_user` extracts `Authorization: Bearer <token>`, validates signature & expiry, verifies user `is_active == True`, and loads `AuthenticatedUser`.
4. `get_workspace_context` resolves `X-Workspace-Id` (or default workspace) and confirms `workspace_members` membership—preventing cross-tenant IDOR on every endpoint.

### 2.2 RBAC Dependencies
- `require_roles("researcher", "reviewer", "admin")` fast-fails with `403 Forbidden` (`ProblemDetail`).
- HITL endpoint `POST /api/v1/runs/{session_id}/decision` enforces `reviewer` or `admin` (allowing the `researcher` owner only when `ALLOW_SELF_APPROVAL=true`).

### 2.3 Security & Correlation Middleware Stack
1. `CorrelationIdMiddleware`: Reads/generates `X-Request-ID`, binds `request_id` and W3C `trace_id` into `structlog.contextvars`, echoes `X-Request-ID` in response headers.
2. `CORSMiddleware`: Strict explicit `CORS_ORIGINS` list from environment (never `*` with credentials).
3. `RateLimitMiddleware`: Redis sliding-window limiter (`rl:user:{id}` / `rl:ip:{ip}`) returning `429 Too Many Requests` with `Retry-After`.
4. `SecurityHeadersMiddleware`: Adds `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`.

---

## 3. Database Session Management

- **Async Engine**: `create_async_engine(DATABASE_URL, pool_size=20, max_overflow=10, pool_pre_ping=True)` + `async_sessionmaker(expire_on_commit=False)`.
- **Request-Scoped UoW (`get_db_session`)**:
  - Opens an `AsyncSession` per HTTP request.
  - Commits on clean completion; rolls back automatically on any raised exception.
  - **Post-Commit Enqueue Rule**: FastAPI services commit PostgreSQL records (`queued` session or `uploaded` document) **before** pushing jobs to Redis (`queue:research` / `queue:ingestion`) so workers never wake up to missing DB rows!
- **Read-Only Query Pool**: Separate `app_readonly` DSN used strictly by `PostgresReadOnlyQueryTool`.

---

## 4. Non-Blocking Background Task Architecture

Long-running CrewAI Flows and PDF ingestion pipelines **never** execute inside FastAPI request handlers or `BackgroundTasks` (which lose jobs if the API pod restarts):

1. `POST /api/v1/runs` -> creates `research_requests` + `research_sessions (status="queued")` -> commits -> pushes `{job_type: "start_run", session_id, workspace_id, traceparent}` to Redis `queue:research` -> returns `202 Accepted` in `< 100ms`.
2. `POST /api/v1/documents` -> streams upload with max-size check to `StorageBackend` -> creates `documents (status="uploaded")` -> commits -> pushes `ingest_document` to Redis `queue:ingestion` -> returns `202 Accepted`.
3. `POST /api/v1/runs/{session_id}/decision` -> atomically updates `research_sessions` with optimistic locking (`WHERE status='awaiting_approval' AND version=:expected`) -> records `approval_history` -> pushes `resume_run` to Redis -> returns `200 OK`.
4. **Dedicated `worker` Service** pops jobs, acquires `lock:session:{session_id}`, restores OTel `traceparent` + Langfuse context, runs `AutonomousResearchFlow` / RAG ingestion, checkpoints to PostgreSQL, and publishes live events to Redis.

---

## 5. Real-Time Execution Status: SSE Primary + Polling Fallback

- **Primary (SSE)**: `GET /api/v1/runs/{session_id}/events`
  - Uses `EventSourceResponse` (`sse-starlette` or Starlette `StreamingResponse`).
  - Replays missed `run_events` from PostgreSQL where `seq > after_seq` (or `Last-Event-ID`), then subscribes to Redis Pub/Sub `run:events:{session_id}` and forwards live JSON frames plus `15s` keepalive comments (`: ping`).
  - Frontend uses `fetch`-based SSE (`Authorization: Bearer` header) so JWTs never appear in URL query strings.
- **Polling Fallback**: `GET /api/v1/runs/{session_id}` returns full snapshot (`status`, `current_stage`, `plan`, `latest_events`, `evaluation`, `report`) for initial page load or restricted proxy environments.

---

## 6. Centralized Exception Handling & Structured Logging

- **Typed Exception Hierarchy (`core/exceptions.py`)**:
  - `AppError(status_code, error_code, title, detail)` -> subclasses `ValidationAppError (422)`, `UnauthorizedError (401)`, `ForbiddenError (403)`, `NotFoundError (404)`, `ConflictError (409)`, `PayloadTooLargeError (413)`, `RateLimitedError (429)`, `DependencyUnavailableError (503)`.
- **Global FastAPI Exception Handlers**:
  - Catch `AppError`, `RequestValidationError`, `SQLAlchemyError` (mapped safely without leaking SQL), and unhandled `Exception` (`500` opaque message + `correlation_id`).
  - Every error returns RFC-7807 `ProblemDetail` JSON (`api-contracts.md`).
- **Structured Logging (`structlog`)**:
  - JSON output in production, colored console in local dev; redacts `password`, `token`, `authorization`, `api_key`; binds `correlation_id`, `user_id`, `workspace_id`, `session_id`.
