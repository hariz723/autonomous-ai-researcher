# ADR-001: Async Worker Decoupling & SSE Real-Time Status Streaming

- **Status:** Proposed (Layer 02 Review)
- **Date:** 2026-12-14
- **Relates to:** `FR-02`, `FR-24`, `NFR-01`, `NFR-02`, `OQ-09`

## Context
Research runs orchestrated by CrewAI Flows execute multi-step LLM reasoning, RAG retrieval, and external HTTP/search calls lasting from tens of seconds to several minutes. Executing Flows inside FastAPI HTTP handlers would block request workers, risk gateway timeouts, and prevent reliable scaling or cancellation. Additionally, the React frontend needs live visibility into Flow phases, active agents, tool calls, and HITL state changes.

## Decision
1. **Asynchronous Execution via Redis Queue + Dedicated Worker**:
   - FastAPI validates requests, writes initial state (`queued`) to PostgreSQL, pushes a job message (`run_id` / `document_id`) to a Redis-backed async job queue, and returns `202 Accepted` immediately.
   - Dedicated Python worker processes consume queued jobs and execute CrewAI Flows and document ingestion pipelines.
2. **Real-Time Updates via Server-Sent Events (SSE) backed by Redis Pub/Sub**:
   - Workers emit structured progress events to a per-run Redis Pub/Sub channel (`run:events:{run_id}`) and append key lifecycle transitions to PostgreSQL (`run_events`).
   - FastAPI exposes `GET /api/v1/runs/{run_id}/events` as an SSE endpoint streaming updates to React (`EventSource` / fetch stream).
   - On reconnect, the client reconciles missed events using the persisted `run_events` sequence / run snapshot endpoint.

## Alternatives Considered
- **WebSockets**: Bi-directional communication is unnecessary because user actions (submit, approve, reject, cancel) are standard REST commands with explicit HTTP status codes and idempotency semantics. SSE works natively over HTTP/1.1 & HTTP/2, simplifies auth/proxies, and auto-reconnects.
- **Short-Polling**: Simple, but increases DB load and introduces status latency above `NFR-02` (<= 2s).

## Consequences
- **Positive**: Non-blocking API; clean separation between web tier and compute-heavy LLM workers; low-latency live UI updates; easy horizontal worker scaling.
- **Negative**: Requires Redis Pub/Sub reliability and snapshot reconciliation on reconnect (since Redis Pub/Sub is fire-and-forget for disconnected listeners, persisted `run_events` in PostgreSQL covers replay).
