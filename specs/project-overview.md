# Project Overview: Autonomous AI Research & Intelligence Platform

**Document Status:** Draft for Review (Layer 01: Project Foundation)  
**Last Updated:** 2026-12-14  

---

## 1. Executive Summary

The **Autonomous AI Research & Intelligence Platform** is a production-oriented, multi-agent AI application built using **Spec-Driven Development (SDD)**. It enables users to submit complex research questions, dynamically constructs and executes multi-step research plans, synthesizes findings from external tools, uploaded documents (RAG), and persistent long-term knowledge, verifies output quality through automated evaluation and self-correction loops, pauses for Human-in-the-Loop (HITL) oversight when required, and produces structured, citation-backed research reports.

## 2. Problem Statement & Product Vision

### 2.1 Problem Statement
Conducting thorough technical, market, or domain research across scattered internal documents and external sources is time-consuming, error-prone, and difficult to audit. Single-prompt LLM wrappers frequently hallucinate, omit citations, fail to cross-verify conflicting sources, and lose institutional knowledge between sessions.

### 2.2 Product Vision
Provide a transparent, reliable, self-hostable research platform where:
- **Planning is dynamic**: Research tasks adapt to the complexity and domain of each request.
- **Agents are specialized and coordinated**: Dedicated agents handle planning, retrieval, web/tool research, synthesis, critique/evaluation, and report writing via CrewAI and CrewAI Flows.
- **Evidence is grounded**: Claims trace back to uploaded document chunks (Qdrant RAG), external sources, or curated long-term knowledge.
- **Quality is enforced**: Automated critics detect gaps or unsupported claims and trigger targeted self-correction before delivery.
- **Humans stay in control**: Configurable HITL checkpoints allow users to review findings and approve or reject outputs with feedback.
- **Execution is observable**: Every run, agent step, tool call, and LLM trace is observable via OpenTelemetry and Langfuse.

## 3. Core Capabilities

1. **Research Request Intake**: Accept structured and natural-language research prompts with configurable scope and constraints.
2. **Dynamic Research Planning**: Decompose user requests into structured, executable sub-tasks and milestones.
3. **Multi-Agent Coordination**: Orchestrate specialized AI agents deterministically and event-driven using CrewAI and CrewAI Flows.
4. **External Tool Execution**: Query external data sources (e.g., web search, web page extraction, specialized APIs) under controlled policies.
5. **Document Retrieval (RAG)**: Ingest, chunk, embed, and retrieve relevant context from user-uploaded documents via Qdrant.
6. **Long-Term Knowledge Management**: Persist verified knowledge across research runs and retrieve relevant prior intelligence for new requests.
7. **Quality Evaluation**: Score intermediate findings and draft reports against grounding, completeness, and consistency criteria.
8. **Self-Correction**: Trigger bounded revision loops when evaluation detects inaccuracies, missing coverage, or weak citations.
9. **Human-in-the-Loop (HITL) Approval**: Pause execution at governance gates so human reviewers can approve, reject, or request revisions.
10. **Structured Report Generation**: Produce structured, readable, exportable reports with explicit source citations and execution metadata.

## 4. Mandated Technology Stack

| Layer | Technology | Role in Platform |
| :--- | :--- | :--- |
| **Language & Runtime** | Python 3.12+ | Primary backend & orchestration runtime |
| **Agent Orchestration** | CrewAI, CrewAI Flows | Specialized agents, tasks, crews, and stateful flow orchestration |
| **LLM & Embeddings** | Ollama | Local/self-hosted LLM inference and embedding generation |
| **Backend API** | FastAPI, Pydantic | REST/streaming APIs, request/response validation, typed contracts |
| **Relational DB & Migrations** | PostgreSQL, SQLAlchemy, Alembic | Persistent metadata, runs, users, approvals, reports, audit logs |
| **Vector Database** | Qdrant | Document chunk embeddings (RAG) and semantic long-term knowledge |
| **Cache / Queue / PubSub** | Redis | Background task queuing, state caching, real-time event streaming |
| **Frontend UI** | React + Vite | Interactive web workspace for intake, monitoring, HITL, and reports |
| **Automated Testing** | Pytest | Unit, integration, and acceptance test suites |
| **Infrastructure** | Docker Compose | Local and single-node containerized orchestration |
| **Observability** | OpenTelemetry, Langfuse | Distributed tracing, metrics, structured logs, and LLM trace evaluation |

## 5. SDD Governance & Lifecycle

Development strictly follows a 10-stage Spec-Driven Development lifecycle, advancing **one approved layer at a time**:

1. Requirements Specification (`specs/requirements.md`)
2. Requirements Clarification
3. Architecture Design (`specs/architecture.md`, `specs/decisions/`)
4. Technical Design (`specs/technical-design.md`, `specs/api-contracts.md`, `specs/database-schema.md`, `specs/security.md`, `specs/testing-strategy.md`)
5. Implementation Planning (`specs/implementation-plan.md`)
6. Implementation (layer-by-layer)
7. Unit Testing
8. Integration Testing
9. Acceptance Testing
10. Documentation & `progress.md` updates

No application code is written until the governing specifications for the active layer are reviewed and approved.
