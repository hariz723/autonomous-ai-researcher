# ADR-005: Ollama Model Routing & Structured Output Resilience

- **Status:** Proposed (Layer 02 Review)
- **Date:** 2026-12-14
- **Relates to:** `FR-03`, `FR-06`, `FR-09`, `FR-15`, `NFR-04`, `TC-05`, `OQ-02`

## Context
Local Ollama models vary widely in parameter size, reasoning quality, context length, and native JSON/tool-calling reliability. Running heavy reasoning models for every trivial extraction step creates latency bottlenecks, while using small models for evaluation or planning reduces reliability.

## Decision
1. **Role-Based Model Routing**:
   - Introduce an `LLMModelRegistry` configured entirely via environment variables (`OLLAMA_BASE_URL`, `OLLAMA_PLANNER_MODEL`, `OLLAMA_RESEARCHER_MODEL`, `OLLAMA_SYNTHESIZER_MODEL`, `OLLAMA_EVALUATOR_MODEL`, `OLLAMA_EMBEDDING_MODEL`), falling back to a single `OLLAMA_DEFAULT_MODEL` if overrides are unset.
2. **Strict Pydantic Output Enforcement & Repair**:
   - All structured agent outputs (Research Plan, Evaluation Scorecard, Knowledge Claims, Structured Report) are validated against Pydantic schemas.
   - On validation failure, execute a bounded schema-repair retry (passing the Pydantic validation error back to the LLM up to `MAX_PARSE_RETRIES=2`) before raising a typed `StructuredOutputError`.
3. **Context & Concurrency Guardrails**:
   - Bound Ollama request timeouts, max prompt token budgets (truncating/summarizing oversized retrieved context deterministically), and worker LLM concurrency to prevent GPU/RAM OOM on local hardware.

## Consequences
- **Positive**: Allows pairing stronger reasoning models (e.g., `qwen2.5:14b` / `llama3.1`) for planning/evaluation with faster models for extraction, without code changes.
- **Negative**: Requires careful prompt engineering and explicit schema repair handling for smaller local models.
