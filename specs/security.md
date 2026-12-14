# Security Architecture & Hardening Specification

**Document Status:** Draft for Review (Layer 10: Testing, Security & Deployment)  
**Last Updated:** 2026-12-14  
**Related Documents:** [layer-05-tools-and-mcp-integration.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-05-tools-and-mcp-integration.md), [layer-08-fastapi-backend.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-08-fastapi-backend.md), [layer-10-testing-security-and-deployment.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-10-testing-security-and-deployment.md)

---

## 1. Security Control Matrix

| Domain | Threat Mitigated | Required Control |
| :--- | :--- | :--- |
| **1. Authentication & Authorization** | Credential theft, privilege escalation, horizontal IDOR | Argon2id password hashing; short-lived JWT (`15–30m`); rotated SHA-256 hashed refresh tokens; `require_roles()` RBAC; server-side `workspace_members` verification; optimistic locking on HITL (`409` on race). `AUTH_MODE=local_single_user` blocked when `ENV=production`. |
| **2. Secrets Management** | Credential leakage in repo, logs, or container layers | Zero hardcoded secrets; `.env` in `.gitignore`; Pydantic `Settings` startup validation; structured log & Langfuse redaction filters for `password`, `token`, `Authorization`, `api_key`; `python-sandbox-mcp` receives zero secrets. |
| **3. Input Validation** | Injection, oversized payloads, malformed data | Strict Pydantic v2 validation (`min_length`, `max_length`, enums, UUID types) on all FastAPI + tool schemas; Zod validation on React forms; SQLAlchemy parameterized queries only (no string SQL interpolation). |
| **4. Prompt Injection Protection** | Indirect prompt injection via PDFs or webpages hijacking tools/HITL | Strip `<script>`, hidden DOM, comments, and Unicode bidi/zero-width chars; fence all external/doc text inside `<untrusted_source>` tags; deterministic Python CrewAI Flow routing & tool allowlists outside LLM control. |
| **5. SSRF Protection** | URL extraction probing internal Docker services or cloud metadata (`169.254.169.254`) | `SafeHTTPClient` enforces `http`/`https`, resolves DNS pre-flight & across max `3` redirects, blocks loopback/RFC1918/link-local/multicast IPs, caps body at `2 MB`, enforces `15s` timeout & `Content-Type` allowlist. |
| **6. Safe File Uploads** | Path traversal, malware/polyglot uploads, zip bombs, disk exhaustion | Extension + magic-byte MIME verification (`python-magic`/header checks); streaming byte counter (`<= 50 MB`); SHA-256 checksum; UUID storage keys (never raw user filename on disk); PDF page/size caps (`<= 1000` pages). |
| **7. User Data Isolation** | Cross-tenant leakage across PostgreSQL, Qdrant, Redis, or CrewAI memory | Mandatory `workspace_id` on all DB repositories; mandatory Qdrant `workspace_id` + `visibility`/`owner_id` filters injected by `VectorStore`; Redis key namespacing; CrewAI `CREWAI_STORAGE_DIR` partitioned per `{workspace_id}/{session_id}` and purged post-run. |
| **8. Rate Limiting** | Brute-force login, API DoS, external search ban | Redis sliding-window rate limits per IP on `/auth/*`, per user on `/runs` & `/documents`, and per domain inside `research-external-mcp`. |
| **9. Audit Logging** | Repudiation, untracked approvals or admin changes | Immutable append-only `approval_history`, `evaluation_results`, and `run_events` tables; correlated JSON logs (`correlation_id`, `user_id`, `workspace_id`, `session_id`); Langfuse/OTel tracing. |
| **10. Sandboxed Code Execution** | RCE / host compromise from LLM-generated Python analytics | `python-sandbox-mcp` executes inside isolated container (`--network=none`, `--read-only`, `--cap-drop=ALL`, non-root UID) + AST import allowlist + `rlimit` (`512MB` RAM, `10s` CPU, `15s` wall-clock). |
