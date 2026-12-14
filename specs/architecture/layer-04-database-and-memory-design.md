# Layer 04: Database and Memory Design

**Layer:** Layer 04 — Database and Memory Design  
**Status:** Draft for Review  
**Last Updated:** 2026-12-14  
**Canonical SDD Artifact:** [specs/database-schema.md](file:///home/hari/projects/autonomous-ai-researcher/specs/database-schema.md)

> This file provides the layer-named view of **Layer 04: Database and Memory Design** under `specs/architecture/`. The complete, authoritative specification—including ER diagram, all table/collection/Redis schemas, SQLAlchemy 2.0 model design, constraints, indexing, Alembic migration plan, CrewAI Memory interaction boundary, retrieval strategy, tenant isolation, retention, and backup/recovery—lives in [specs/database-schema.md](file:///home/hari/projects/autonomous-ai-researcher/specs/database-schema.md).

---

## Quick Architectural Summary

1. **PostgreSQL (System of Record)**: `users`, `workspaces`, `workspace_members`, `documents`, `request_documents`, `research_requests`, `research_sessions` (with optimistic `version`), `flow_checkpoints`, `agent_executions`, `task_executions`, `evaluation_results`, `research_reports`, `approval_history`, `source_citations`, `knowledge_entries`, `run_events`.
2. **Qdrant (Semantic Vector Index)**: Two cosine-indexed collections (`document_chunks` and `knowledge_entries`) with mandatory `workspace_id` payload pre-filtering.
3. **Redis (Ephemeral Coordination & Cache)**: Job queues (`queue:research`, `queue:ingestion`, `queue:dlq`), session status snapshots, distributed run locks, Pub/Sub event streams, rate-limit counters, and short-TTL query caches.
4. **CrewAI Memory (Session-Scoped Working Memory)**: `ShortTermMemory` and `EntityMemory` isolated strictly per `{workspace_id}/{session_id}` using Ollama embeddings; `ContextualMemory` combines session context with read-only workspace-filtered Qdrant retrieval. CrewAI never auto-writes unverified outputs to global long-term storage—verified knowledge commits happen transactionally via `KnowledgeService` only after QA/HITL approval.
