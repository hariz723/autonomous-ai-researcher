# Layer 05 Tools & MCP Open Questions

**Relates to:** [implementation_plan_layer_05.md](file:///home/hari/.gemini/antigravity-cli/brain/647460e8-1193-4dbd-822d-929835b01515/implementation_plan_layer_05.md), [layer-05-tools-and-mcp-integration.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-05-tools-and-mcp-integration.md)

---

## Q-L5-01: Web Search & HTML Extraction Dependencies
- **Option A (Suggested): Use already-installed `httpx` + `beautifulsoup4` + `lxml` for DuckDuckGo HTML/SearXNG, arXiv Atom, Wikipedia REST, and optional Tavily/Serper** (zero extra native dependencies, fast clean packaging).
- **Option B: Also install `ddgs` and `trafilatura` packages** (richer article readability heuristics, adds extra transitive packages).

**Suggestion:** **Option A**  
**Selected:** `Option A` (`httpx` + `beautifulsoup4` + `lxml`)

---

## Q-L5-02: Python Sandbox MCP Transport Mode
- **Option A (Suggested): Ephemeral isolated `stdio` subprocess (`StdioServerParameters`) with `resource.setrlimit` and stripped environment (`env={}`)** (plus `Dockerfile.sandbox` container config in Layer 10).
- **Option B: Always require a separate running HTTP `python-sandbox-mcp` container even in unit/local runs**.

**Suggestion:** **Option A**  
**Selected:** `Option A` (Isolated `stdio` subprocess with `resource.setrlimit` and empty `env={}`)

---

## Q-L5-03: Automated Test Network Policy
- **Option A (Suggested): Keep all automated `pytest` tests 100% deterministic with `httpx.MockTransport` (zero flaky live internet calls in CI)**, plus a documented manual live smoke check.
- **Option B: Include live internet search tests inside default `pytest` run**.

**Suggestion:** **Option A**  
**Selected:** `Option A` (Deterministic `httpx.MockTransport` in `pytest`)
