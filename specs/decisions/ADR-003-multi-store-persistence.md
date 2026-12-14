# ADR-003: Multi-Store Persistence Strategy (PostgreSQL, Qdrant, Redis)

- **Status:** Proposed (Layer 02 Review)
- **Date:** 2026-12-14
- **Relates to:** `FR-04`–`FR-08`, `FR-12`–`FR-14`, `FR-22`, `FR-25`, `NFR-07`

## Context
The platform manages structured transactional entities (users, runs, plans, reports, approvals), high-dimensional semantic embeddings (document chunks, long-term knowledge), and transient high-throughput operational state (queues, locks, live event streams).

## Decision
Assign strict single-responsibility data ownership across the three data stores:
1. **PostgreSQL (Authoritative System of Record)**:
   - Users, roles, workspaces/ownership, API metadata.
   - Research runs, dynamic research plans, step checkpoints, run event audit logs.
   - Uploaded document metadata (`document_id`, SHA-256 hash, storage path, ingestion status, chunk count).
   - Structured citations/evidence snapshots, evaluation scorecards, approval decisions, final reports, and long-term knowledge canonical records (status, confidence, provenance, soft-delete/versioning).
2. **Qdrant (Semantic Vector Index)**:
   - Collection `document_chunks`: dense vectors from Ollama embeddings + filterable payload (`document_id`, `workspace_id`, `run_id`, `chunk_index`, `page_number`, `source_title`) + text chunk payload.
   - Collection `knowledge_entries`: dense vectors for verified long-term knowledge items + payload (`knowledge_id`, `workspace_id`, `topic`, `status`, `confidence`, `source_run_id`).
   - All Qdrant vectors reference canonical PostgreSQL IDs so metadata filtering, deletion, and provenance audits stay consistent.
3. **Redis (Ephemeral Queue, Coordination & Pub/Sub)**:
   - Background job queues (research runs, document ingestion).
   - Distributed locks (e.g., per-run execution lock preventing double worker execution).
   - Pub/Sub channels (`run:events:{run_id}`) for real-time SSE streaming.
   - Short-TTL caches (e.g., rate-limit counters, health check cache).

## Consequences
- **Positive**: Clear consistency boundaries; PostgreSQL enforces ACID guarantees and relational integrity while Qdrant handles fast ANN vector search and Redis handles low-latency messaging.
- **Negative**: Cross-store writes (e.g., PostgreSQL + Qdrant during document indexing or knowledge deletion) require compensating/idempotent cleanup jobs to avoid orphaned vectors.
