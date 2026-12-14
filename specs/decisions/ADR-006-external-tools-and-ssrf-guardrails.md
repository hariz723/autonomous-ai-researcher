# ADR-006: Pluggable External Research Tools & SSRF Guardrails

- **Status:** Proposed (Layer 02 Review)
- **Date:** 2026-12-14
- **Relates to:** `FR-10`, `NFR-05`, Risk Mitigation (SSRF & Rate Limits), `OQ-03`

## Context
Autonomous research agents need to query external web search engines, academic/knowledge APIs, and fetch web page contents. Unconstrained HTTP fetching introduces Server-Side Request Forgery (SSRF) risks against internal Docker services (`postgres`, `qdrant`, `redis`, `ollama`, cloud metadata IPs) as well as memory exhaustion from oversized or binary responses.

## Decision
1. **Standardized Tool Interface & Registry**:
   - Define an internal `ResearchTool` adapter abstraction wrapped into CrewAI tools (`BaseTool`), returning typed `ToolResult` objects with explicit source URL, title, retrieval timestamp, excerpt, and error status.
   - Initial pluggable providers:
     - **Local/Keyless**: DuckDuckGo Search (or self-hosted SearXNG via `SEARXNG_URL`), Wikipedia, arXiv, and hardened HTTP Web Page Extractor (`httpx` + `trafilatura`).
     - **Optional API-Keyed**: Tavily / Serper (activated automatically only when env keys `TAVILY_API_KEY` / `SERPER_API_KEY` are configured).
2. **Mandatory Outbound Security & Safety Layer (`SafeHTTPClient`)**:
   - Enforce `http`/`https` schemes only; resolve DNS and reject loopback, private RFC1918, link-local (`169.254.0.0/16`), and multicast IPs (re-checked across redirects).
   - Enforce configurable domain allowlist/blocklist, per-tool timeouts (e.g., 15s), max response size cap (e.g., 2 MB), and Redis-backed per-domain rate limiting.
   - Never raise raw unhandled HTTP exceptions into CrewAI loops; return structured `ToolError` messages so agents can adapt or log gaps.

## Consequences
- **Positive**: Safe outbound execution inside Docker networks; works immediately without paid API keys while supporting commercial search APIs via configuration.
- **Negative**: Some JavaScript-heavy SPAs cannot be parsed via static HTTP fetching (accepted trade-off in v1 to avoid heavy headless browser attack surface unless explicitly added later).
