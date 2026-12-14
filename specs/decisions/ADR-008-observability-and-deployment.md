# ADR-008: Observability (OpenTelemetry + Langfuse) & Docker Compose Topology

- **Status:** Proposed (Layer 02 Review)
- **Date:** 2026-12-14
- **Relates to:** `BR-06`, `NFR-06`, `NFR-09`, `OQ-09`

## Context
Multi-agent LLM workflows are notoriously hard to debug without unified correlation across HTTP requests, background workers, SQL queries, vector searches, and multi-step LLM/tool prompts. Simultaneously, local developers may run Ollama on a GPU host while deploying Langfuse either inside Docker Compose or externally.

## Decision
1. **Correlated Dual Observability**:
   - **OpenTelemetry (OTel)**: Instrument FastAPI, background worker jobs, SQLAlchemy, Redis, and HTTPX. Propagate W3C `traceparent` across API -> Redis job payload -> Worker. Export OTLP spans/metrics when `OTEL_EXPORTER_OTLP_ENDPOINT` is set, or structured JSON logs when disabled.
   - **Langfuse**: Wrap CrewAI Flow runs, agent executions, tool calls, and Ollama LLM/embedding generations with Langfuse traces/spans tagged by `run_id`, `user_id`, and `flow_stage`, controlled by `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `LANGFUSE_HOST` (graceful no-op when unconfigured).
   - **Structured Logging**: Emit JSON logs (`structlog` or standard JSON formatter) binding `trace_id`, `run_id`, and `component`.
2. **Modular Docker Compose Profiles**:
   - Core default services: `frontend` (React + Vite/Nginx), `api` (FastAPI), `worker` (CrewAI + Ingestion), `postgres`, `qdrant`, `redis`.
   - Default Ollama connection: configurable `OLLAMA_BASE_URL` (supporting `http://host.docker.internal:11434` for host GPU Ollama).
   - Optional Compose profiles: `--profile ollama` (containerized Ollama) and `--profile observability` (OTel Collector / Jaeger / self-hosted Langfuse stack if desired) so baseline startup stays lightweight while full-stack telemetry is one flag away.

## Consequences
- **Positive**: End-to-end trace visibility from browser click to LLM token generation; flexible local GPU or containerized deployment.
- **Negative**: Care must be taken to redact sensitive headers/credentials and avoid crashing runs if Langfuse/OTel collectors are temporarily unreachable (async/non-blocking exporters).
