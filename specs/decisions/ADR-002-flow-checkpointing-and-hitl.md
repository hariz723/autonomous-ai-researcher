# ADR-002: Database-Backed CrewAI Flow Checkpointing & HITL State Machine

- **Status:** Proposed (Layer 02 Review)
- **Date:** 2026-12-14
- **Relates to:** `FR-11`, `FR-18`, `FR-19`, `FR-20`, `NFR-03`, `OQ-07`

## Context
CrewAI Flows coordinate multi-stage execution (`planning -> researching -> synthesizing -> evaluating -> self_correcting -> awaiting_approval -> completed/rejected/failed`). When a run pauses for Human-in-the-Loop (HITL) approval, hours or days may pass before a human responds, during which worker containers may restart or redeploy.

## Decision
1. **Explicit State Machine & PostgreSQL Checkpoints**:
   - Persist serializable Flow state (`ResearchFlowState` Pydantic model serialized as JSONB) and current checkpoint stage in PostgreSQL (`flow_checkpoints` / `research_runs`) after every major Flow listener/router transition.
   - Use CrewAI Flows `@start`, `@listen`, and `@router` decorators backed by explicit checkpoint load/save hooks.
2. **Pause & Resume Mechanics for HITL**:
   - When an HITL gate triggers (`plan_approval` in supervised mode, `low_confidence_gate`, or `report_approval`), the worker persists the checkpoint, transitions `research_runs.status = 'awaiting_approval'`, emits an SSE event, and exits the active worker job cleanly (freeing worker concurrency).
   - When the user calls `POST /api/v1/runs/{run_id}/decision` (`approve` or `reject` with feedback), FastAPI atomically transitions the run status using optimistic locking (`WHERE status = 'awaiting_approval'`), records the `approval_decisions` audit row, and enqueues a resume job into Redis.
   - The worker reloads the persisted `ResearchFlowState` from PostgreSQL and resumes from the post-HITL Flow step (`finalize_and_commit_knowledge` or `targeted_revision`).

## Alternatives Considered
- **Keeping Worker Task Blocked/Suspended in Memory**: Wastes worker slots and loses state on container restart.
- **Storing Flow State Only in Redis**: Risks eviction or data loss on Redis restart.

## Consequences
- **Positive**: Zero worker idle blocking during HITL; resilient to worker restarts; optimistic locking prevents duplicate concurrent approvals (`409 Conflict`).
- **Negative**: Requires versioned Pydantic state schemas (`schema_version`) so checkpoints remain deserializable across minor updates.
