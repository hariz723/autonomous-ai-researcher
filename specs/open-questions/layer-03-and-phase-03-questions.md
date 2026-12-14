# Layer 03 & Phase 3 Open Questions

**Relates to:** [implementation_plan_phase_03.md](file:///home/hari/.gemini/antigravity-cli/brain/647460e8-1193-4dbd-822d-929835b01515/implementation_plan_phase_03.md), [implementation_plan_layer_03_groq_and_multi_agent.md](file:///home/hari/.gemini/antigravity-cli/brain/647460e8-1193-4dbd-822d-929835b01515/implementation_plan_layer_03_groq_and_multi_agent.md), [implementation-plan.md](file:///home/hari/projects/autonomous-ai-researcher/specs/implementation-plan.md)

---

## Q-L3-01: Which Scope Should `"Layor 03 implementation"` Execute Right Now?
Two plans are currently open: **Phase 3 (RAG & Document Pipeline)** from `specs/implementation-plan.md` vs. **Layer 03 (CrewAI Multi-Agent Architecture + Groq)** from `specs/architecture/layer-03-multi-agent-architecture.md`.

- **Option A (Suggested): Recommended Dependency Order — Update Layer 03/ADR-005 docs + Groq config, and implement Phase 3 (RAG & Document Pipeline) first**
  - Builds `StorageBackend`, PDF/TXT/MD/DOCX extractors, chunker, Ollama embeddings, Qdrant hybrid `VectorStore`, ingestion worker, and `/api/v1/documents` first so Tools (`Phase 4`) and CrewAI Agents (`Phase 5` / `Layer 03`) have real RAG retrieval ready.
- **Option B: Implement Layer 03 Multi-Agent Orchestration (`src/app/orchestration/`) immediately**
  - Installs `crewai[litellm]` + `crewai-tools`, updates `ADR-005`/`layer-03`, and implements `LLMModelRegistry` (Ollama + Groq), all 11 Agents, 4 Crews, `PostgresFlowPersistence`, and `AutonomousResearchFlow` now using protocol/stub interfaces for RAG & MCP tools (wired later in Phases 3–4).

**Suggestion:** **Option A** (clean dependency order; zero stub throwaway work).  
**Selected:** `Option B` (Implement Layer 03 Multi-Agent Orchestration + Groq immediately with stub/protocol tool interfaces)

---

## Q-L3-02: Default Groq Models (`Q-GROQ-01`)
- **Option A (Suggested): `groq/llama-3.3-70b-versatile` (reasoning/planning/evaluation/synthesis) + `groq/llama-3.1-8b-instant` (fast extraction/research), keeping Ollama `nomic-embed-text` for embeddings**
- **Option B: Single Groq model (`groq/llama-3.3-70b-versatile`) for all agent roles**
- **Option C: Custom Groq model IDs (specify exact model names)**

**Suggestion:** **Option A**  
**Selected:** `Option A` (`groq/llama-3.3-70b-versatile` reasoning + `groq/llama-3.1-8b-instant` fast; Ollama `nomic-embed-text` embeddings)

---

## Q-L3-03: Per-Request Provider Override & Private Document Guardrail (`Q-GROQ-02`)
- **Option A (Suggested): Allow `llm_provider: "default" | "ollama" | "groq"` per research request, and block `"groq"` when `visibility="private"` documents are attached unless `ALLOW_CLOUD_LLM_WITH_PRIVATE_DOCS=true`**
- **Option B: Allow `"groq"` unconditionally on all documents (no private-doc cloud block)**
- **Option C: System-wide `LLM_PROVIDER` env var only (no per-request override in API/UI)**

**Suggestion:** **Option A**  
**Selected:** `Option A` (Allow per-request `llm_provider`; block `groq` on `visibility="private"` docs unless `ALLOW_CLOUD_LLM_WITH_PRIVATE_DOCS=true`)

---

## Q-L3-04: Pull Ollama Embedding Model (`nomic-embed-text`)
`ollama list` currently shows `qwen3.5:latest` and `qwen3.5:4b`, without `nomic-embed-text` pulled locally.
- **Option A (Suggested): Allow running `ollama pull nomic-embed-text` during Phase 3 RAG verification**
- **Option B: Do not pull models automatically; verify Phase 3 RAG with mocked `EmbeddingProvider` + live Qdrant only**

**Suggestion:** **Option A** (required for live end-to-end RAG ingestion/search on local Ollama).  
**Selected:** `Option A` (Allow `ollama pull nomic-embed-text` for RAG verification)
