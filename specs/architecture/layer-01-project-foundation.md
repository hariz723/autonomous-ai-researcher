# Layer 01: Project Foundation

**Layer:** Layer 01 — Project Foundation  
**Status:** Approved (Baseline for Layer 02)  
**Last Updated:** 2026-12-14  
**Canonical SDD Artifacts:** [project-overview.md](file:///home/hari/projects/autonomous-ai-researcher/specs/project-overview.md), [requirements.md](file:///home/hari/projects/autonomous-ai-researcher/specs/requirements.md)

> This file provides the consolidated layer-named view of **Layer 01: Project Foundation**. Canonical Master Prompt SDD paths remain maintained at `specs/project-overview.md` and `specs/requirements.md`.

---

## Part A: Project Overview

### 1. Executive Summary
The **Autonomous AI Research & Intelligence Platform** is a production-oriented, multi-agent AI application built using **Spec-Driven Development (SDD)**. It enables users to submit complex research questions, dynamically constructs and executes multi-step research plans, synthesizes findings from external tools, uploaded documents (RAG), and persistent long-term knowledge, verifies output quality through automated evaluation and self-correction loops, pauses for Human-in-the-Loop (HITL) oversight when required, and produces structured, citation-backed research reports.

### 2. Core Capabilities
1. **Research Request Intake**: Accept structured and natural-language research prompts with configurable scope and constraints.
2. **Dynamic Research Planning**: Decompose user requests into structured, executable sub-tasks and milestones.
3. **Multi-Agent Coordination**: Orchestrate specialized AI agents deterministically and event-driven using CrewAI and CrewAI Flows.
4. **External Tool Execution**: Query external data sources (web search, web page extraction, specialized APIs) under controlled policies.
5. **Document Retrieval (RAG)**: Ingest, chunk, embed, and retrieve relevant context from user-uploaded documents via Qdrant.
6. **Long-Term Knowledge Management**: Persist verified knowledge across research runs and retrieve relevant prior intelligence for new requests.
7. **Quality Evaluation**: Score intermediate findings and draft reports against grounding, completeness, and consistency criteria.
8. **Self-Correction**: Trigger bounded revision loops when evaluation detects inaccuracies, missing coverage, or weak citations.
9. **Human-in-the-Loop (HITL) Approval**: Pause execution at governance gates so human reviewers can approve, reject, or request revisions.
10. **Structured Report Generation**: Produce structured, readable, exportable reports with explicit source citations and execution metadata.

### 3. Mandated Technology Stack
- **Language & Runtime**: Python 3.12+
- **Agent Orchestration**: CrewAI, CrewAI Flows
- **LLM & Embeddings**: Ollama
- **Backend API**: FastAPI, Pydantic
- **Relational DB & Migrations**: PostgreSQL, SQLAlchemy, Alembic
- **Vector Database**: Qdrant
- **Cache / Queue / PubSub**: Redis
- **Frontend UI**: React + Vite
- **Automated Testing**: Pytest
- **Containerization**: Docker Compose
- **Observability**: OpenTelemetry, Langfuse

---

## Part B: Requirements Specification Summary

### 1. Business Requirements (`BR-01`–`BR-07`)
- **BR-01**: Accelerate Deep Research via automated planning, search, RAG retrieval, and synthesis.
- **BR-02**: Ensure Evidence-Backed Reliability with verifiable citations per substantive claim.
- **BR-03**: Maintain Data Sovereignty & Privacy via local/self-hosted Ollama and local storage.
- **BR-04**: Preserve Institutional Knowledge across runs.
- **BR-05**: Enforce Human Oversight & Governance via HITL approval gates.
- **BR-06**: Provide Full Auditability & Observability via OpenTelemetry, Langfuse, and PostgreSQL audit logs.
- **BR-07**: Deliver Production-Ready Maintainability via typed Pydantic contracts, SOLID modules, Alembic migrations, and Pytest coverage.

### 2. Functional Requirements (`FR-01`–`FR-25`)
- **Intake & Planning (`FR-01`–`FR-04`)**: Validated research requests (`run_id`, `queued` state), dynamic inspectable research plans.
- **Document Upload & RAG (`FR-05`–`FR-08`)**: File validation, extraction, chunking, Ollama embeddings, Qdrant indexing, ingestion status tracking.
- **Multi-Agent Execution & Tools (`FR-09`–`FR-11`)**: CrewAI + CrewAI Flows coordination, standardized external tools, persisted Flow checkpoints.
- **Long-Term Knowledge (`FR-12`–`FR-14`)**: Pre-research retrieval, post-evaluation/approval extraction & deduplication, knowledge browsing/curation.
- **Evaluation & Self-Correction (`FR-15`–`FR-17`)**: Grounding/completeness/consistency scoring, bounded self-correction loops, revision audit records.
- **HITL Approval (`FR-18`–`FR-20`)**: Pause in `awaiting_approval`, Approve/Reject with feedback, resume Flow from checkpoint.
- **Reports & Export (`FR-21`–`FR-23`)**: Structured persisted reports with citations, UI rendering, downloadable exports.
- **Live Status & History (`FR-24`–`FR-25`)**: Real-time Flow/agent status streaming and searchable/filterable run archive.

### 3. Non-Functional Requirements (`NFR-01`–`NFR-10`)
- Async non-blocking job API (`NFR-01`), real-time UI updates `<= 2s` (`NFR-02`), durable checkpoint resumability (`NFR-03`), bounded LLM/tool timeouts & loop caps (`NFR-04`), secret hygiene & SSRF/upload security (`NFR-05`), structured JSON logs + OTel + Langfuse (`NFR-06`), Alembic + Pydantic v2 integrity (`NFR-07`), automated Pytest coverage (`NFR-08`), Docker Compose portability (`NFR-09`), clear UI citations & HITL UX (`NFR-10`).

### 4. User Roles & Permissions
- **Researcher**: Submit requests, upload/manage own documents, monitor runs, review findings, download reports, view history.
- **Reviewer / Approver**: Inspect findings/citations/scorecards, approve or reject generated reports with feedback, curate long-term knowledge.
- **Administrator**: Manage users/roles, Ollama model mappings, external tool allowlists/rate limits, HITL policies, system observability.
- **System / Agent Worker**: Execute queued jobs, read authorized docs/knowledge, run tools, write checkpoints/reports (cannot self-approve HITL gates).

### 5. Main User Workflows (`UC-01`–`UC-08`)
1. Submit a research request (`UC-01`)
2. Upload research documents (`UC-02`)
3. Execute autonomous research (`UC-03`)
4. View agent execution status (`UC-04`)
5. Review research findings (`UC-05`)
6. Approve or reject generated reports (`UC-06`)
7. Download final reports (`UC-07`)
8. View previous research history (`UC-08`)

### 6. System Boundaries, Assumptions, Risks & Acceptance Criteria
Full details for system boundaries, trust boundaries, assumptions/constraints, risks/mitigations, edge cases, acceptance criteria (`AC-L1-01`–`AC-L1-03`, `AC-01`–`AC-10`), and open clarifications (`OQ-01`–`OQ-09`) are maintained in [requirements.md](file:///home/hari/projects/autonomous-ai-researcher/specs/requirements.md).
