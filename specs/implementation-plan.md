# Implementation Plan (Layer-by-Layer SDD Execution)

**Document Status:** Draft for Review  
**Last Updated:** 2026-12-14  
**Related Documents:** [project-overview.md](file:///home/hari/projects/autonomous-ai-researcher/specs/project-overview.md), [architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture.md), [progress.md](file:///home/hari/projects/autonomous-ai-researcher/progress.md)

---

## 1. Repository Layout Decision Before Coding

Before generating code for Implementation Layer 1, please confirm one repository layout choice based on the two conventions referenced across the session:
- **Option A (Spec-Kit / `src` layout from Layer 10 prompt)**: `src/` (backend + orchestration), `frontend/`, `tests/`, `docs/`, `docker-compose.yml`, plus optionally symlinking/organizing `.specify/` and `specs/001..010` or keeping `specs/architecture/layer-01..10`.
- **Option B (Architecture Layer 02 layout)**: `backend/`, `frontend/`, `specs/` (keeping current `specs/architecture/layer-01..10` and `specs/*.md` unchanged), `docker-compose.yml`.

## 2. Incremental Implementation Phases (One Approved Scope at a Time)

| Phase | Scope | Key Deliverables | Verification Gate |
| :--- | :--- | :--- | :--- |
| **Phase 1** | **Infrastructure & Core Config** | `docker-compose.yml`, `.env.example`, `pyproject.toml`, `core/config.py`, `core/logging.py`, `core/exceptions.py`, `core/telemetry.py`, `/health/*` | Containers boot; `/health/ready` green; config/logging unit tests pass |
| **Phase 2** | **Database, Migrations & Auth** | SQLAlchemy 2.0 ORM models, Alembic initial migration, repositories, JWT + Argon2id + RBAC (`auth`, `users`, `workspaces`) | Migration up/down tests + auth/RBAC integration tests pass |
| **Phase 3** | **RAG & Document Pipeline** | `StorageBackend`, PDF/TXT/MD/DOCX extractors, cleaner, chunker, `OllamaEmbeddingProvider`, Qdrant hybrid `VectorStore`, ingestion worker, `/documents` API | Unit + Qdrant/ingestion integration + access control tests pass |
| **Phase 4** | **Tools & MCP Servers** | `research-external-mcp`, `research-documents-mcp`, `python-sandbox-mcp` (`FastMCP`), CrewAI `BaseTool` wrappers (`QdrantRetrievalTool`, `PostgresReadOnlyQueryTool`, `CitationVerificationTool`, `ReportGenerationTool`) | Tool unit + negative security tests (SSRF, AST sandbox, read-only DB) pass |
| **Phase 5** | **CrewAI Agents, Crews & Master Flow** | 11 Agents, 4 Crews, `AutonomousResearchFlow` + `PostgresFlowPersistence`, evaluation scorecard, partial section regeneration, HITL gates, SSE `EventBus` | Mocked Agent, Flow loop-cap/stagnation, and HITL pause/resume tests pass |
| **Phase 6** | **FastAPI Run, HITL, Report & Knowledge Endpoints** | `/runs`, `/runs/{id}/events` (SSE), `/runs/{id}/decision`, `/reports/{id}/download` (MD/JSON/PDF/DOCX), `/knowledge`, `/settings` | Full API integration tests (including `409` race & IDOR tests) pass |
| **Phase 7** | **React + Vite + Tailwind Frontend** | 10 pages, `AppShell`, `AuthProvider`, SSE monitor, `AgentTimeline`, `CitationDrawer`, `ApprovalDashboard`, `DocumentLibrary`, `History`, `Settings` | `tsc`, `vite build`, and Vitest + RTL suite pass |
| **Phase 8** | **E2E, RAG Eval & Hardening** | Playwright E2E suite, RAG golden benchmark, security audit (`pip-audit`/`npm audit`), backup/restore drill, Production Readiness Checklist sign-off | All checklist gates verified with recorded command outputs |
