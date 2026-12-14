# Layer 02: System Architecture

**Layer:** Layer 02 — System Architecture  
**Status:** Draft for Review  
**Last Updated:** 2026-12-14  
**Canonical SDD Artifacts:** [architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture.md), `specs/decisions/ADR-001`–`ADR-008`

> This file provides the layer-named view of **Layer 02: System Architecture**. Canonical Master Prompt SDD paths remain maintained at `specs/architecture.md` and `specs/decisions/`.

---

## 1. High-Level Architecture Summary

The system uses a decoupled, event-driven multi-tier architecture:
- **Presentation Tier**: React + Vite SPA communicating over `/api/v1/*` REST endpoints and Server-Sent Events (SSE).
- **API Tier**: FastAPI backend handling Pydantic validation, JWT/RBAC auth, upload ingestion intake, HITL optimistic state transitions, and SSE streaming.
- **Orchestration & Worker Tier**: Python async workers executing CrewAI multi-agent Crews inside deterministic CrewAI Flows (`@start`, `@listen`, `@router`) with PostgreSQL state checkpointing.
- **Persistence & Messaging Tier**:
  - **PostgreSQL**: System of record (users, runs, plans, checkpoints, citations, scorecards, approvals, reports, canonical long-term knowledge).
  - **Qdrant**: Semantic vector index (`document_chunks` and `knowledge_entries` collections) with workspace/run payload filtering.
  - **Redis**: Async job queues, distributed run locks, rate-limit counters, and Pub/Sub event bus.
  - **StorageBackend**: Abstracted binary file store (Docker volume default, S3/MinIO swappable).
- **AI, Tools & Observability**: Ollama (`OLLAMA_BASE_URL`), SSRF-hardened external tools (`SafeHTTPClient`), OpenTelemetry (W3C trace propagation), and Langfuse LLM tracing.

## 2. Architecture Components & Links

For full diagrams, module tree, Flow state machine, data flows, auth, error handling, deployment topology, security/scalability analysis, and Architecture Decision Records, see:
- **Complete Architecture Specification**: [specs/architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture.md)
- **Architecture Decision Records**:
  - [ADR-001: Async Execution & SSE](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-001-async-execution-and-sse.md)
  - [ADR-002: Flow Checkpointing & HITL](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-002-flow-checkpointing-and-hitl.md)
  - [ADR-003: Multi-Store Persistence](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-003-multi-store-persistence.md)
  - [ADR-004: Auth & RBAC](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-004-auth-and-rbac.md)
  - [ADR-005: Ollama Model Routing](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-005-ollama-model-routing.md)
  - [ADR-006: External Tools & SSRF Guardrails](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-006-external-tools-and-ssrf-guardrails.md)
  - [ADR-007: Document Storage & RAG](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-007-document-storage-and-rag.md)
  - [ADR-008: Observability & Deployment](file:///home/hari/projects/autonomous-ai-researcher/specs/decisions/ADR-008-observability-and-deployment.md)
