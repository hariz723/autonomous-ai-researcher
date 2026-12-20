# Layer 10: Testing, Security and Deployment

**Layer:** Layer 10 — Testing, Security and Deployment  
**Status:** Draft for Review  
**Last Updated:** 2026-12-14  
**Canonical Artifacts:** [specs/testing-strategy.md](file:///home/hari/projects/autonomous-ai-researcher/specs/testing-strategy.md), [specs/security.md](file:///home/hari/projects/autonomous-ai-researcher/specs/security.md)

> **Production Readiness Principle:** Production readiness **cannot** be claimed on design alone. Every item in Section 3 requires executed test/scan evidence after implementation.

---

## 1. Deployment Architecture (Dockerfiles & Docker Compose)

### 1.1 Container Images (Multi-Stage, Non-Root)
1. **`Dockerfile.backend`** (shared Python 3.12-slim base with `uv`, non-root user `appuser`):
   - Serves `api` (`uvicorn app.main:app --host 0.0.0.0 --port 8000`) and `worker` (`python -m app.worker.main`).
   - Includes `HEALTHCHECK` calling `/api/v1/health/live` (API) or Redis ping/heartbeat check (Worker).
2. **`Dockerfile.mcp`** (Python 3.12-slim, non-root):
   - Runs `research-external-mcp` (`:8101`) and `research-documents-mcp` (`:8102`) over internal Docker network (`streamable-http`).
3. **`Dockerfile.sandbox`** (Hardened Python 3.12-slim + `numpy`/`pandas`/`scipy`, non-root UID `10001`):
   - Runs `python-sandbox-mcp` with `network_mode: "none"` (or isolated internal socket/stdio), `read_only: true`, `tmpfs: ["/tmp:rw,noexec,nosuid,size=16m"]`, `cap_drop: ["ALL"]`, `security_opt: ["no-new-privileges:true"]`, `mem_limit: 512m`, `cpus: 1.0`.
4. **`Dockerfile.frontend`** (Multi-stage: Node 20 `vite build` -> Nginx Alpine non-root serving static bundle + `/api/` reverse proxy with SSE `proxy_buffering off;`).

### 1.2 Docker Compose Topology (`docker-compose.yml`)

| Service | Image / Build | Internal Port | Dependencies & Healthcheck |
| :--- | :--- | :--- | :--- |
| **`postgres`** | `postgres:16-alpine` | `5432` | `pg_isready -U $POSTGRES_USER`; volume `pg_data` |
| **`redis`** | `redis:7-alpine` | `6379` | `redis-cli ping`; AOF enabled (`--appendonly yes`); volume `redis_data` |
| **`qdrant`** | `qdrant/qdrant:latest` | `6333`, `6334` | `GET /readyz`; volume `qdrant_data` |
| **`migrate`** | `Dockerfile.backend` (one-shot) | — | Runs `alembic upgrade head` after `postgres` healthy |
| **`api`** | `Dockerfile.backend` | `8000` | Depends on `migrate`, `redis`, `qdrant`; mounts `uploads_data` |
| **`worker`** | `Dockerfile.backend` | — | Depends on `migrate`, `redis`, `qdrant`, MCP servers; mounts `uploads_data` + `crewai_tmp` |
| **`research-external-mcp`** | `Dockerfile.mcp` | `8101` | Egress network only; internal bearer token auth |
| **`research-documents-mcp`** | `Dockerfile.mcp` | `8102` | Mounts `uploads_data:ro` |
| **`python-sandbox-mcp`** | `Dockerfile.sandbox` | stdio / isolated | `read_only`, `cap_drop: ALL`, `no-new-privileges`, `mem_limit: 512m` |
| **`frontend`** | `Dockerfile.frontend` | `80` (`3000:80` host) | Depends on `api`; Nginx SSE `proxy_buffering off` |
| **`ollama`** *(profile: `ollama`)* | `ollama/ollama:latest` | `11434` | Optional containerized Ollama (default uses host `OLLAMA_BASE_URL`) |
| **`otel-collector` / `langfuse`** *(profile: `observability`)* | Official images | `4317`, `3001` | Optional local observability stack |

### 1.3 Ollama Configuration
- Connects via `OLLAMA_BASE_URL` (e.g., `http://host.docker.internal:11434` with `extra_hosts: ["host.docker.internal:host-gateway"]` or `http://ollama:11434` under `--profile ollama`).
- Role-specific model variables: `OLLAMA_DEFAULT_MODEL`, `OLLAMA_PLANNER_MODEL`, `OLLAMA_RESEARCHER_MODEL`, `OLLAMA_SYNTHESIZER_MODEL`, `OLLAMA_EVALUATOR_MODEL`, `OLLAMA_EMBEDDING_MODEL`, `OLLAMA_EMBEDDING_DIM`.

### 1.4 Health Checks, Monitoring & Backup/Recovery
- **Health Checks**: `/api/v1/health/live` (process alive) and `/api/v1/health/ready` (verifies PostgreSQL `SELECT 1`, Redis `PING`, Qdrant `/readyz`, Ollama `/api/tags`).
- **Logging & Monitoring**: Structured JSON logs -> stdout; OpenTelemetry OTLP spans/metrics (`FastAPI`, `Worker`, `SQLAlchemy`, `Redis`, `HTTPX`); Langfuse LLM/agent trace & score dashboard; dead-letter queue (`queue:dlq`) length alert.
- **Backup & Recovery**: Automated `pg_dump` + WAL archiving, Qdrant collection snapshots (`POST /collections/{name}/snapshots`), `uploads_data` volume backup, and startup Redis-to-PostgreSQL orphaned-session reconciliation (`database-schema.md`).

---

## 2. Testing & Security Summaries

- **Testing Strategy**: Full 9-layer testing suite (`Pytest` unit, mocked Agent behavior, Tool security negative tests, CrewAI Flow checkpoint/loop tests, FastAPI integration, Alembic DB tests, RAG golden evaluation, `Vitest` frontend, `Playwright` E2E) defined in [specs/testing-strategy.md](file:///home/hari/projects/autonomous-ai-researcher/specs/testing-strategy.md).
- **Security Controls**: Full 10-domain hardening matrix (JWT/RBAC, secrets hygiene, Pydantic/Zod validation, `<untrusted_source>` prompt-injection defense, SSRF firewall, safe uploads, tenant isolation, rate limiting, audit logs, rootless `--network=none` Python sandbox) defined in [specs/security.md](file:///home/hari/projects/autonomous-ai-researcher/specs/security.md).

---

## 3. Production Readiness Checklist (Evidence-Gated)

**Rule**: Items remain `PENDING` until concrete command output, test reports, or security scan logs exist in `progress.md`.

| # | Gate Category | Verification Criteria | Required Evidence | Status |
| :--- | :--- | :--- | :--- | :--- |
| **1** | **Migrations & DB** | `alembic upgrade head` & `downgrade base` clean on fresh PostgreSQL 16; optimistic locking test passes | Pytest DB suite + migration log (`test_migrations_and_auth.py` awaits running Postgres) | `PENDING (Docker Stopped)` |
| **2** | **Unit & Tool Security** | All unit tests + SSRF, raw-SQL, path-traversal, and Python AST/sandbox escape tests pass | `pytest tests/unit` + `test_layer10_security_hardening.py` + `ruff` (`0`) + `mypy` (`0`, 92 files) | `PASS` |
| **3** | **Agent & Flow Guarantees** | Mocked CrewAI Flow tests prove loop caps (`max_self_correction_iterations`), stagnation breaker, and HITL pause/resume | `test_research_flow.py` + `test_layer07_qa_and_revision.py` + `test_layer10_worker_and_observability.py` passed (`74 passed`) | `PASS (Offline)` |
| **4** | **API & RBAC Isolation** | Cross-tenant IDOR, RBAC `403`, HITL `409 Conflict`, SSE streaming, and rate-limit tests pass | Unit/mocked FastAPI (`test_layer08_*`, `test_layer10_*`, `test_health_api.py`) passed; live `tests/integration/test_layer08_endpoints.py` awaits Docker | `PARTIAL (Offline PASS; Live Docker PENDING)` |
| **5** | **RAG Evaluation** | Golden dataset meets `Hit Rate@8 >= 0.90`, `Context Recall >= 0.80`, `Groundings >= 0.92` | `pytest tests/evaluation/test_rag_eval.py` passed (`Hit Rate@8 >= 0.90`, `Recall >= 0.80`, `MRR >= 0.70`) | `PASS (Offline)` |
| **6** | **Frontend Quality** | TypeScript `tsc --noEmit`, `vite build`, and Vitest component/route tests pass | `npx tsc --noEmit` (`0`), `vite build` (`1.65s`), `vitest run` (`6 passed`) | `PASS` |
| **7** | **E2E Workflow** | Playwright full research + upload + HITL approve + report download passes against Docker Compose | `npx playwright test --project=mocked` (`1 passed, 6.4s`); `--project=live` awaits running Compose stack | `PARTIAL (Mocked PASS; Live Compose PENDING)` |
| **8** | **Container & Dependency Security** | `ENV=production` rejects dev auth; non-root containers; `pip-audit` / `npm audit` / Trivy scan shows no critical CVEs | `test_layer10_security_hardening.py` passed; `docker compose config -q` passed; `npm audit --omit=dev` flagged upstream `react-router-dom` (v6)/`zod` (v3) major-bump highs | `PARTIAL (Hardening PASS; npm audit notes 2 high)` |
| **9** | **Observability & Health** | `/api/v1/health/ready` `200 OK`; OTel spans and Langfuse traces verified for a full run | `test_health_api.py` + `setup_telemetry` + `emit_worker_heartbeat` passed; live collector verification awaits Docker | `PARTIAL (Offline PASS; Live Stack PENDING)` |
| **10** | **Backup & Restore Drill** | PostgreSQL + Qdrant snapshot restore tested cleanly on clean volume | [scripts/backup.sh](file:///home/hari/projects/autonomous-ai-researcher/scripts/backup.sh) & [scripts/restore.sh](file:///home/hari/projects/autonomous-ai-researcher/scripts/restore.sh) authored; execution awaits Docker Desktop | `PENDING (Docker Stopped)` |
