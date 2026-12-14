# Technical Design Specification

**Document Status:** Draft for Review (Layers 08–10 Foundation)  
**Last Updated:** 2026-12-14  
**Related Documents:** [architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture.md), [api-contracts.md](file:///home/hari/projects/autonomous-ai-researcher/specs/api-contracts.md), [database-schema.md](file:///home/hari/projects/autonomous-ai-researcher/specs/database-schema.md), [layer-08-fastapi-backend.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-08-fastapi-backend.md)

---

## 1. Backend Runtime Design (`backend/app`)

### 1.1 Configuration (`core/config.py`)
- Uses `pydantic_settings.BaseSettings` (`SettingsConfigDict(env_file=".env", case_sensitive=False)`).
- Startup validator rejects insecure defaults in production (`ENV=production`):
  - `AUTH_MODE=local_single_user` is forbidden when `ENV=production`.
  - `JWT_SECRET_KEY` must be `>= 32` characters and non-default.
  - Zero credentials or API keys ever appear in code defaults.

### 1.2 Lifespan & Resource Management (`main.py`)
- FastAPI `lifespan` async context manager initializes once at startup and closes cleanly at shutdown:
  1. Async SQLAlchemy engine (`create_async_engine`, pool size/overflow configurable) + separate read-only engine (`app_readonly` DSN).
  2. Async Redis client (`redis.asyncio.Redis`).
  3. Async Qdrant client (`AsyncQdrantClient`) + startup collection/payload-index verification + Ollama embedding dimension check (`Layer 06`).
  4. OpenTelemetry tracer/meter provider + Langfuse client initialization.

### 1.3 Dependency Injection & Unit-of-Work
- `get_db()` yields an `AsyncSession` per request, committing on success and rolling back on exception.
- Repositories (`UserRepository`, `DocumentRepository`, `ResearchRepository`, `ReportRepository`, `KnowledgeRepository`) accept `AsyncSession` and enforce `workspace_id` parameters.
- Services (`AuthService`, `DocumentService`, `RunService`, `ReportService`, `KnowledgeService`) encapsulate business transactions, enqueue Redis jobs after DB commit (`post-commit dispatch`), and emit events via `EventBus`.

### 1.4 Report Export Rendering (`ReportService`)
- **Markdown**: Deterministic Jinja2/string builder from `StructuredResearchReport` with normalized `[C-XXX]` citation footnotes.
- **JSON**: Canonical `StructuredResearchReport.model_dump_json(indent=2)`.
- **PDF**: HTML template (strictly escaped) rendered via `weasyprint` (or `reportlab` fallback) in threadpool (`asyncio.to_thread`) with optional `DRAFT / UNAPPROVED` watermark if exported prior to approval.
- **DOCX**: `python-docx` structured builder mirroring sections, tables, and references.

### 1.5 Background Worker Architecture (`worker/main.py`)
- Asynchronous worker loop consuming `queue:research` and `queue:ingestion` via Redis `BRPOPLPUSH` / Redis Streams (with consumer groups + `XACK`).
- Concurrency controlled by `asyncio.Semaphore(WORKER_RESEARCH_CONCURRENCY)` and `WORKER_INGESTION_CONCURRENCY` so local Ollama GPU memory is never oversubscribed.
- **Lock Heartbeat**: Active `start_run` / `resume_run` jobs spawn a background heartbeat task renewing `lock:session:{session_id}` TTL every `30s`.
- **Graceful Shutdown**: On `SIGTERM`, stops dequeuing new jobs, allows in-flight checkpoint step to persist, releases locks cleanly, and exits.
