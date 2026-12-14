# Testing Strategy Specification

**Document Status:** Draft for Review (Layer 10: Testing, Security & Deployment)  
**Last Updated:** 2026-12-14  
**Related Documents:** [layer-10-testing-security-and-deployment.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-10-testing-security-and-deployment.md), [requirements.md](file:///home/hari/projects/autonomous-ai-researcher/specs/requirements.md), [layer-06-rag-knowledge-system.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-06-rag-knowledge-system.md)

---

## 1. Testing Pyramid & Coverage Policy

All tests are automated and executed against real or isolated test doubles with **zero live internet dependency in CI unit/integration runs** and **strict non-skipping policy**:

| Test Layer | Tooling | Execution Trigger | Required Scope |
| :--- | :--- | :--- | :--- |
| **1. Pytest Unit Tests** | `pytest`, `pytest-asyncio`, `pytest-cov` | Every commit / PR | Domain schemas, chunker, cleaner, SSRF IP validator, AST Python sandbox checker, HITL router guards, export formatters (`>= 85%` coverage target on core services/rag/tools). |
| **2. Agent Behavior Tests** | `pytest` + Deterministic Mock LLM / Replay Fixtures | Every PR | Verifies each of the 11 agents' prompt/tool bindings, `output_pydantic` validation, repair retries, `Task(guardrail=...)` rejection/pass behavior, and `allow_delegation` boundaries. |
| **3. Tool & Security Negative Tests** | `pytest` + Mock HTTPX / Local `FastMCP` test client | Every PR | Tests all 10 tools + negative security cases: SSRF loopback/169.254/redirect bypass attempts, raw SQL injection attempts on `PostgresReadOnlyQueryTool`, AST sandbox escapes (`os`, `subprocess`, `eval`), corrupt/oversize/zip-bomb uploads, `<untrusted_source>` fencing. |
| **4. CrewAI Flow Tests** | `pytest` + In-Memory/Test PostgreSQL `PostgresFlowPersistence` | Every PR | Verifies `@start`, `@listen`, `@router`, parallel `Research Crew` / `Analysis Crew` execution, `max_self_correction_iterations` cap, stagnation early exit, HITL checkpoint pause & resume, and crash recovery. |
| **5. API Integration Tests** | `pytest` + `httpx.AsyncClient` + Test PostgreSQL & Redis | Every PR | Full FastAPI lifecycle: register/login/refresh, RBAC `403`, cross-tenant IDOR `404/403`, multipart upload `202`, run submit `202`, SSE stream frames, optimistic HITL `409 Conflict`, report download formats. |
| **6. Database & Migration Tests** | `pytest` + `alembic` + Ephemeral PostgreSQL | Every PR | Clean `alembic upgrade head` -> `downgrade base` -> `upgrade head` roundtrip; constraint checks; optimistic `version` race test; workspace isolation queries. |
| **7. RAG Evaluation Tests** | `pytest` + Golden Dataset + Local Ollama/Mock Embeddings | Nightly / Release Gate | Measures `Hit Rate@8 >= 0.90`, `Context Recall@8 >= 0.80`, `MRR >= 0.70`, `Context Precision@8 >= 0.65`, `Claim Grounding Rate >= 0.92`, `Citation Precision >= 0.95`. |
| **8. Frontend Tests** | `Vitest` + `React Testing Library` + `MSW` | Every PR | Form validation (Zod), protected/role routes, SSE monitor rendering, CitationDrawer interaction, ApprovalDashboard optimistic conflict UX, ErrorBanner RFC-7807 rendering. |
| **9. End-to-End (E2E) Tests** | `Playwright` against Docker Compose test stack | Pre-release / Staging | Full user journey: Login -> Upload PDF -> Submit Supervised Run -> Monitor SSE -> Approve Plan -> Auto-QA -> Approve Report -> Download Markdown/PDF -> Verify History & Long-Term Knowledge. |

---

## 2. CI Execution Rules

- **Strict Evidence Rule**: No test suite may be reported as passing unless actually executed after the final edit with all assertions passing and zero silenced failures (`pytest.skip` on broken tests is prohibited).
- **Deterministic Mocking**: Unit, Agent, Flow, and API integration tests use deterministic fake Ollama responses / recorded fixtures so CI executes in seconds without GPU dependency; nightly/staging suites validate live Ollama + Qdrant + Playwright integration.
