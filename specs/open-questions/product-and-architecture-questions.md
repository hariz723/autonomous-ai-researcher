# Product & Architecture Open Questions (`OQ-01`–`OQ-09`)

**Relates to:** [requirements.md](file:///home/hari/projects/autonomous-ai-researcher/specs/requirements.md), [architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture.md), `specs/decisions/ADR-001`–`ADR-008`

---

## OQ-01: Authentication & Tenancy Model
- **Option A (Suggested — `ADR-004`): Multi-user JWT + Workspace Isolation (`AUTH_MODE=jwt` default, with non-prod `local_single_user` dev toggle)**
  - Supports Researchers, Reviewers, and Admins with isolated workspaces (`workspace_id`).
- **Option B: Single-user local-only mode (no login UI or JWT)**
  - Faster setup, but cannot enforce RBAC or multi-user approval separation.
- **Option C: Strict enterprise OIDC/OAuth2 SSO only**
  - Requires external IdP setup before local testing.

**Suggestion:** **Option A**  
**Selected:** `Option A` (`AUTH_MODE=jwt` default with non-prod `local_single_user` toggle + Workspace Isolation)

---

## OQ-02: HITL Role Separation & Self-Approval
- **Option A (Suggested — `ADR-004`): Configurable `ALLOW_SELF_APPROVAL` flag (`true` for solo/dev, `false` for strict reviewer sign-off)**
  - Lets solo users test the full HITL loop while supporting separate `Reviewer` governance in production.
- **Option B: Strict separation always (`Reviewer` / `Admin` only)**
  - Prevents single-user testing without switching accounts.

**Suggestion:** **Option A**  
**Selected:** `Option A` (Configurable `ALLOW_SELF_APPROVAL` flag)

---

## OQ-03: Initial External Research Tools
- **Option A (Suggested — `ADR-006`): Keyless defaults (DuckDuckGo / SearXNG, arXiv, Wikipedia, SSRF-safe HTTP/trafilatura) + optional env-keyed Tavily/Serper**
  - Works out of the box with zero paid API keys, upgrades automatically when keys are configured.
- **Option B: Paid search API required (Tavily/Serper only)**
  - Higher search quality, fails if user has no API key.
- **Option C: Offline RAG-only mode (external search disabled)**
  - Maximum privacy, no live web research.

**Suggestion:** **Option A**  
**Selected:** `Option A` (Keyless DuckDuckGo/SearXNG, arXiv, Wikipedia, SSRF-safe HTTP + optional keyed Tavily/Serper)

---

## OQ-04: Document Formats, Size Limits & Storage
- **Option A (Suggested — `ADR-007`, `Layer 06`): PDF, TXT, MD, DOCX (`50 MB` max/file), `StorageBackend` local Docker volume (S3-swappable), supporting both Workspace Library & Run-Attached docs**
- **Option B: Add CSV/HTML/PPTX in v1 + require MinIO/S3 container from Phase 1**
  - Richer ingestion, heavier initial Docker footprint.

**Suggestion:** **Option A** (note: CSV tabular summary tool already exists in Layer 03/05; adding `.csv` text ingestion later is trivial).  
**Selected:** `Option A` (PDF, TXT, MD, DOCX up to 50 MB; `StorageBackend` local Docker volume; Workspace + Run-attached)

---

## OQ-05: Long-Term Knowledge Write Policy & UI CRUD
- **Option A (Suggested — `Layer 04`, `Layer 07`): Extract atomic verified claims + store in PostgreSQL & Qdrant ONLY after QA + HITL Approval, with UI browse/edit/archive in Settings**
- **Option B: Auto-commit immediately after automated QA passes (without waiting for human approval)**
- **Option C: Read-only in UI (no edit/delete UI)**

**Suggestion:** **Option A** (prevents unverified or rejected claims from polluting institutional memory).  
**Selected:** `Option A` (Commit verified claims only after QA + HITL Approval; UI CRUD in Settings)

---

## OQ-06: Self-Correction Loop Budget & Quality Thresholds
- **Option A (Suggested — `Layer 07`): `MAX_SELF_CORRECTION_ITERATIONS=2`, `EVAL_MIN_OVERALL_SCORE=0.80`, `EVAL_MIN_GROUNDING_SCORE=0.80`, zero contradicted/unverified-critical claims, plus stagnation early-exit**
- **Option B: Aggressive `max_iterations=4` and `0.90` threshold** (higher local Ollama latency).
- **Option C: Minimal `max_iterations=1` and `0.70` threshold** (faster, less thorough).

**Suggestion:** **Option A**  
**Selected:** `Option A` (`MAX_SELF_CORRECTION_ITERATIONS=2`, `EVAL_MIN_OVERALL_SCORE=0.80`, stagnation early-exit)

---

## OQ-07: HITL Pause Triggers & Rejection Behavior
- **Option A (Suggested — `Layer 03`, `Layer 07`): Per-request `execution_mode` (`supervised` = Plan + Report gates; `autonomous` = Report gate + QA escalations), and Rejection supports both `request_revision` (up to `MAX_HITL_REVISIONS=2`) and `terminal_reject`**
- **Option B: Always pause after Plan AND Report for every request**
- **Option C: Pause only on final Report; rejection is always terminal**

**Suggestion:** **Option A**  
**Selected:** `Option A` (`supervised` / `autonomous` modes; rejection supports `request_revision` up to 2 and `terminal_reject`)

---

## OQ-08: Report Export Formats & Draft Access
- **Option A (Suggested — `Layer 08`, `Layer 09`): Markdown, JSON, PDF, and DOCX; finalized reports downloadable normally, unapproved drafts blocked or watermarked (`REQUIRE_APPROVAL_FOR_EXPORT` configurable)**
- **Option B: Markdown + JSON only in v1** (simpler dependencies, skips `weasyprint`/`python-docx`).

**Suggestion:** **Option A**  
**Selected:** `Option A` (Markdown, JSON, PDF, DOCX; `REQUIRE_APPROVAL_FOR_EXPORT` configurable)

---

## OQ-09: Live Streaming & Compose Topology (Ollama / Langfuse)
- **Option A (Suggested — `ADR-001`, `ADR-008`): SSE (`@microsoft/fetch-event-source`) for live status; core Compose runs `postgres`, `redis`, `qdrant`, `api`, `worker`, `mcp`, `frontend`; host Ollama via `OLLAMA_BASE_URL` + optional `--profile ollama` and `--profile observability`**
- **Option B: WebSockets instead of SSE + always start containerized Ollama and Langfuse by default**

**Suggestion:** **Option A** (keeps baseline startup fast and uses your already-installed host Ollama `0.40.11`).  
**Selected:** `Option A` (SSE live status; core Compose services; host Ollama + optional `--profile ollama` / `--profile observability`)
