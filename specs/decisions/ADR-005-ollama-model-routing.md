# ADR-005: Multi-Provider Model Routing (Ollama + Groq API) & Structured Output Resilience

- **Status:** Accepted (Updated for Layer 03 Dual-Provider Implementation)
- **Date:** 2026-12-14
- **Relates to:** `FR-03`, `FR-06`, `FR-09`, `FR-15`, `NFR-04`, `TC-05`, `OQ-02`, `Q-L3-02`, `Q-L3-03`

## Context
Local Ollama models provide full data sovereignty (`BR-03`) and zero API cost, while Groq Cloud API provides ultra-low-latency inference on larger open-weights models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`). At the same time, private workspace documents may require strict local-only processing unless explicitly permitted for cloud inference.

## Decision
1. **Dual-Provider Role-Based Routing (`LLMModelRegistry`)**:
   - Support `LLM_PROVIDER = ollama | groq | hybrid` via environment configuration (`OLLAMA_*` and `GROQ_*` variables), plus optional per-request `llm_provider` override (`default | ollama | groq`).
   - Ollama routes via `crewai.LLM(model="ollama/<name>", base_url=OLLAMA_BASE_URL)`; Groq routes via `crewai.LLM(model="groq/<name>", api_key=GROQ_API_KEY)` (CrewAI LiteLLM integration).
   - RAG embeddings remain local on Ollama (`OLLAMA_EMBEDDING_MODEL=nomic-embed-text`).
2. **Private Document Privacy Guardrail**:
   - Enforce `ALLOW_CLOUD_LLM_WITH_PRIVATE_DOCS` (`false` by default): if a research request attaches `visibility="private"` documents and selects or resolves to `"groq"`, reject or block cloud dispatch unless explicitly enabled.
3. **Strict Pydantic Output Enforcement & Provider-Aware Throttling**:
   - All structured agent outputs validate against Pydantic v2 schemas (`output_pydantic` + `Task(guardrail=...)`).
   - Crews dynamically apply `GROQ_MAX_RPM` or local Ollama concurrency bounds.

## Consequences
- **Positive**: Seamless switching between local privacy (`ollama`), cloud speed (`groq`), or mixed per-role routing (`hybrid`) without modifying agent or flow code.
- **Negative**: Requires `crewai[litellm]` dependency and explicit secret validation/redaction for `GROQ_API_KEY`.
