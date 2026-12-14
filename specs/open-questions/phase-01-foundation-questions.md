# Phase 1 Implementation Open Questions

**Relates to:** [implementation_plan.md](file:///home/hari/.gemini/antigravity-cli/brain/647460e8-1193-4dbd-822d-929835b01515/implementation_plan.md), [layer-01-project-foundation.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-01-project-foundation.md)

---

## Q-01: Repository Directory Layout
Which folder layout should Phase 1 create for backend, tests, and frontend code?

- **Option A (Suggested): `src/` + `tests/` + `frontend/` + `docs/`**
  - Matches the Layer 10 directory structure (`src/app/...`, `tests/unit/...`, `tests/integration/...`, `frontend/`, `docs/`).
  - Standard modern Python `src`-layout preventing accidental root import shadowing under `uv` and `pytest`.
- **Option B: `backend/` + `frontend/`**
  - Matches the Layer 02 diagram (`backend/app/...`, `backend/tests/...`, `frontend/`).
  - Keeps Python tests nested inside `backend/`.
- **Option C: Hybrid `src/` + `tests/` + `.specify/` + `specs/001..010/`**
  - Same code layout as Option A, plus mirrors/organizes spec files into `.specify/` and `specs/001-project-foundation/`..`specs/010-testing-deployment/`.

**Suggestion:** **Option A** (cleanest Python packaging with `uv` while keeping existing `specs/` intact).  
**Selected:** `Option A` (`src/` + `tests/` + `frontend/` + `docs/`)

---

## Q-02: Local Ollama Model Mapping
Local check (`ollama list`) detected `qwen3.5:latest` (6.6 GB) and `qwen3.5:4b` (3.3 GB), with no embedding model pulled yet. How should `.env.example` configure default models?

- **Option A (Suggested): Role-split local defaults + `nomic-embed-text`**
  - `OLLAMA_DEFAULT_MODEL=qwen3.5:latest` (Planner, Research Lead, Tech Analyst, Fact Checker, Reviewer, Synthesizer)
  - `OLLAMA_FAST_MODEL=qwen3.5:4b` (Web Search, Doc Analysis, RAG Retrieval, Data Analyst)
  - `OLLAMA_EMBEDDING_MODEL=nomic-embed-text` (`768` dims — pull before Phase 3 RAG)
- **Option B: Single model everywhere (`qwen3.5:latest`)**
  - Simpler VRAM swap behavior on single GPU, slower on parallel lightweight tasks.
- **Option C: Lightweight everywhere (`qwen3.5:4b`) + `all-minilm` (`384` dims)**
  - Fastest execution and lowest RAM/VRAM footprint, slightly lower reasoning/eval accuracy.

**Suggestion:** **Option A** (balances reasoning accuracy and parallel speed on local hardware).  
**Selected:** `Option A` (`qwen3.5:latest` + `qwen3.5:4b` + `nomic-embed-text`)

---

## Q-03: Live Docker Compose Verification in Phase 1
During Phase 1 verification, how should `postgres`, `redis`, and `qdrant` be verified?

- **Option A (Suggested): Start base containers via `docker compose up -d postgres redis qdrant` and test `/api/v1/health/ready` live**
  - Proves real container networking, ports, credentials, and healthchecks work immediately.
- **Option B: Validate `docker compose config` and run Pytest with mocked dependency probes only**
  - Avoids starting Docker containers yet; live readiness verified later in Phase 2.

**Suggestion:** **Option A** (catches port/auth/network issues in Phase 1 before writing ORM models).  
**Selected:** `Option A` (Start `postgres`, `redis`, `qdrant` and verify `/api/v1/health/ready` live)
