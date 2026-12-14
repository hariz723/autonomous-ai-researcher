# Layer 09: React Frontend Architecture & UI Specifications

**Layer:** Layer 09 — React Frontend  
**Status:** Draft for Review  
**Last Updated:** 2026-12-14  
**Related Artifacts:** [api-contracts.md](file:///home/hari/projects/autonomous-ai-researcher/specs/api-contracts.md), [layer-07-self-correction-and-hitl.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-07-self-correction-and-hitl.md), [layer-08-fastapi-backend.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-08-fastapi-backend.md), [progress.md](file:///home/hari/projects/autonomous-ai-researcher/progress.md)

> **Implementation Boundary:** This document specifies the React + Vite + Tailwind CSS component hierarchy, routing, API/SSE integration, and UI/UX contracts. No frontend source code will be generated until approved.

---

## 1. Frontend Stack & Design Principles

- **Core Stack**: React 18+, TypeScript (strict), Vite, Tailwind CSS, React Router v6, TanStack Query (server state & caching), React Hook Form + Zod (form validation aligned with FastAPI Pydantic schemas), `@microsoft/fetch-event-source` (authenticated SSE streaming), Lucide icons.
- **Design Direction**: Clean, high-clarity intelligence workspace with high-contrast status semantics (`queued`, `running`, `awaiting_approval`, `self_correcting`, `completed`, `rejected`, `failed`), scannable evidence cards, and transparent citation provenance.
- **Responsive Layout**:
  - Desktop (`>= 1024px`): Persistent left navigation rail (`240px`) + fluid main canvas + slide-over Citation/Evidence Inspector drawer (`420px`).
  - Tablet/Mobile (`< 1024px`): Collapsible drawer navigation, stacked single-column cards, horizontal scrollable timeline/tables.

---

## 2. Routing & Protected Routes

| Route | Page | Access Guard | Purpose |
| :--- | :--- | :--- | :--- |
| `/login` | **1. Login & Registration** | Public (redirects to `/` if authenticated) | Sign in, register (if enabled), token session bootstrap |
| `/` | **2. Dashboard** | `ProtectedRoute` | KPI summary, active runs, pending HITL alerts, recent reports |
| `/research/new` | **3. New Research Request** | `ProtectedRoute` (`researcher+`) | Submit topic, constraints, mode, attach/upload documents |
| `/runs/:sessionId` | **4. Research Execution Monitor** | `ProtectedRoute` | Live Flow progress stepper, plan view, scorecard, HITL banner |
| `/runs/:sessionId/timeline` | **5. Agent Activity Timeline** | `ProtectedRoute` | Detailed Crew -> Agent -> Task -> Tool call execution timeline |
| `/documents` | **6. Document Management** | `ProtectedRoute` | Drag-and-drop upload, ingestion status, versioning, visibility, delete |
| `/reports/:reportId` | **7. Research Report Viewer** | `ProtectedRoute` | Interactive report preview, clickable `[C-XXX]` citations, export downloads |
| `/approvals` | **8. Human Approval Dashboard** | `RoleGate(reviewer, admin, or owner if self-approval)` | Pending HITL queue (`plan_approval` & `report_approval`), diff/scorecard inspection, Approve/Reject |
| `/history` | **9. Research History** | `ProtectedRoute` | Searchable, filterable archive of past requests, runs, and approval outcomes |
| `/settings` | **10. Settings** | `ProtectedRoute` (Admin tab gated to `admin`) | Profile, active workspace, runtime model/threshold viewer (admin overrides), knowledge explorer link |

---

## 3. Component Hierarchy

```text
App
├── AuthProvider (JWT in memory + refresh rotation + workspace switcher)
├── QueryClientProvider (TanStack Query global cache + error handling)
├── ToastProvider (Non-blocking notifications for SSE/HITL/uploads)
└── Router
    ├── AuthLayout
    │   └── LoginRegisterPage
    └── ProtectedRoute -> AppShell (Responsive Sidebar + Topbar + WorkspaceBadge + UserMenu)
        ├── DashboardPage
        │   ├── StatCardGrid (Active Runs, Pending Approvals, Indexed Docs, Verified Knowledge)
        │   ├── PendingApprovalsBanner
        │   └── RecentRunsTable
        ├── NewResearchPage
        │   ├── ResearchPromptForm (React Hook Form + Zod)
        │   ├── ExecutionModeSelector (Autonomous vs. Supervised, Standard vs. Deep)
        │   └── DocumentAttachmentPicker (Select existing + Inline FileDropzone)
        ├── ExecutionMonitorPage
        │   ├── RunHeaderBar (StatusBadge, Cancel/Retry actions, ElapsedTimer, SSEConnectionPill)
        │   ├── FlowProgressStepper (Planning -> Researching -> Analyzing -> Synthesizing -> Evaluating -> HITL -> Done)
        │   ├── ResearchPlanCard (Collapsible sub-questions & tracks)
        │   ├── HITLActionBanner (Links to Approval Console or inline Approve/Reject modal)
        │   ├── EvaluationScorecardCard (Grounding, Completeness, Consistency, Issues list)
        │   └── LiveAgentSummaryFeed (Latest SSE events + link to full Timeline)
        ├── AgentTimelinePage
        │   ├── CrewSwimlaneFilter
        │   └── AgentActivityTimeline (Expandable AgentExecutionItem -> TaskExecutionItem -> ToolCallChip)
        ├── DocumentLibraryPage
        │   ├── FileDropzone (Multi-file drag & drop, size/MIME pre-check, upload progress)
        │   └── DocumentTable (StatusBadge, Version pill, Visibility badge, Re-index/Delete)
        ├── ReportViewerPage
        │   ├── ReportToolbar (Version selector, ApprovalBadge, ExportDropdown: MD/JSON/PDF/DOCX)
        │   ├── MarkdownReportRenderer (Custom `[C-XXX]` inline citation button parser)
        │   ├── LimitationsAndConflictsPanel
        │   └── CitationDrawer (Slide-over showing verbatim excerpt, doc page/section, or cached URL)
        ├── ApprovalDashboardPage
        │   ├── ApprovalQueueList (Pending plan & report gates with escalation warnings)
        │   └── ApprovalReviewWorkspace
        │       ├── ScorecardAndIssuesPanel
        │       ├── ReportOrPlanPreview
        │       └── HITLDecisionForm (Approve / Request Revision / Terminal Reject + Feedback + optimistic version)
        ├── HistoryPage
        │   ├── HistoryFilterBar (Search, Status multi-select, Date range)
        │   └── ResearchHistoryTable (Paginated, links to Monitor / Timeline / Report)
        └── SettingsPage
            ├── ProfileAndWorkspaceTab
            ├── KnowledgeExplorerTab (Browse/search verified long-term knowledge; edit/delete for reviewer/admin)
            └── RuntimeThresholdsAdminTab (`RoleGate(admin)` — read/update evaluation & loop limits)
```

---

## 4. Detailed Page Specifications (10 Required Pages)

### 1. Login and Registration (`/login`)
- **Fields & Validation (Zod)**: Email format, full name (`>= 2` chars on register), password (`>= 10` chars on register).
- **States**: Submit spinner, inline field errors, `401`/`422` `ErrorBanner`, optional single-user local dev indicator banner if backend reports `AUTH_MODE=local_single_user`.

### 2. Dashboard (`/`)
- **Content**: 4 summary metric cards, prominent `Awaiting Your Approval` callout when HITL queue > 0, active running sessions with live status pills, and quick CTA `New Research`.

### 3. New Research Request (`/research/new`)
- **Form Schema**: `title` (`3..255`), `prompt` (`10..10000`), `execution_mode` (`supervised | autonomous`), `research_depth` (`standard | deep`), `attached_document_ids`, `allow_external_search`, `allow_workspace_rag_fallback`.
- **UX**: Allows uploading new PDF/TXT/MD/DOCX inline via `FileDropzone` and immediately attaching returned `document_id`s once accepted (`202`). Blocks submit while form is invalid or upload in flight; redirects to `/runs/{session_id}` on `202 Accepted`.

### 4. Research Execution Monitor (`/runs/:sessionId`)
- **Real-Time Integration**: Subscribes via authenticated SSE (`useRunEventStream(sessionId)`) with automatic reconnect (`Last-Event-ID`) and snapshot fallback polling every `10s` only if SSE drops.
- **Visualizations**:
  - 7-stage horizontal `FlowProgressStepper` highlighting current phase and active self-correction badge (`Revision 1/2`).
  - Dynamic `ResearchPlanCard` showing generated sub-questions and assigned tracks.
  - `EvaluationScorecardCard` rendering progress bars for Grounding, Completeness, Consistency, and exact `EvaluationIssue` feedback items.
  - Contextual `HITLActionBanner` when `status === "awaiting_approval"` (with escalation warning if `max_self_correction_reached` or `revision_stagnation`).

### 5. Agent Activity Timeline (`/runs/:sessionId/timeline`)
- **Visualization**: Chronological vertical timeline grouped by Crew (`Research Crew`, `Analysis Crew`, `Knowledge Crew`, `Quality Assurance Crew`).
- **Drilldown**: Clicking any Agent/Task node expands LLM model used, iteration count, duration, sanitized tool invocations (`web_search`, `search_qdrant_knowledge`, `run_python_analysis`, etc.), and error/retry badges.

### 6. Document Management (`/documents`)
- **Upload UX**: Multi-file `FileDropzone` validating `.pdf`, `.txt`, `.md`, `.docx` and max MB client-side before `POST /api/v1/documents`.
- **Features**: Filter by status (`uploaded`, `processing`, `indexed`, `failed`), show `chunk_count`, `version_number` (`v1`, `v2`), `visibility` (`workspace | private`), deduplication toast when SHA-256 matches an existing doc, and confirmation modal before delete.

### 7. Research Report Viewer (`/reports/:reportId`)
- **Preview & Citation Traceability**:
  - Renders structured Executive Summary, Methodology, Thematic Sections, Comparison Tables, and Limitations.
  - Inline `[C-001]` tags render as interactive citation pills; clicking opens `CitationDrawer` displaying exact source title, type (`document | web | knowledge`), page/section, retrieval timestamp, and verbatim excerpt.
- **Download**: Export menu triggers `GET /api/v1/reports/{report_id}/download?format=...` for `Markdown`, `JSON`, `PDF`, and `DOCX` with loading spinner and error toast if export is blocked (`rejected`).

### 8. Human Approval Dashboard (`/approvals`)
- **Queue + Split Review Pane**:
  - Left pane: Queue of runs in `awaiting_approval` sorted oldest-first, badged by gate (`Plan Approval` vs. `Report Approval`) and escalation flags.
  - Right pane: Interactive preview of the Research Plan or Report + `EvaluationScorecardCard` + `ApprovalHistoryList`.
  - Decision controls: **Approve**, **Request Revision** (requires feedback text), or **Terminal Reject** (requires reason). Passes `expected_version` and handles `409 Conflict` cleanly by refreshing state and alerting the reviewer if another reviewer acted first.

### 9. Research History (`/history`)
- **Features**: Server-paginated table with keyword search, status filter chips, and date range picker. Each row shows Title, Mode, Status, QA Score, Approval Outcome, Created/Duration, and direct links to Monitor, Timeline, and Report.

### 10. Settings (`/settings`)
- **Tabs**:
  - **Profile & Workspace**: User details, role badge, workspace switcher.
  - **Long-Term Knowledge**: Searchable table of verified workspace `knowledge_entries` with provenance links (and edit/archive actions for `reviewer`/`admin`).
  - **Runtime & Thresholds (Admin Only)**: Displays active Ollama model bindings and lets `admin` update evaluation thresholds & loop caps (`PATCH /api/v1/settings/thresholds`).

---

## 5. FastAPI Integration, SSE Justification & State Handling

1. **Why SSE (`@microsoft/fetch-event-source`) over WebSockets**:
   - Server-to-client execution progress is unidirectional; mutations (`submit`, `approve`, `cancel`) require explicit REST idempotency and HTTP status codes (`202`, `409`, `422`).
   - Using `fetch`-based SSE allows sending `Authorization: Bearer <token>` in headers (never exposing JWTs in URL query strings) and automatic token refresh on `401`.
2. **Loading & Error State Standards**:
   - Every async view renders explicit **Skeleton** placeholders while loading, **EmptyState** with CTA when zero records exist, and **ErrorBanner** parsing FastAPI RFC-7807 `ProblemDetail` (`title`, `detail`, `correlation_id` copy button).
   - Automatic JWT refresh interceptor refreshes expired access tokens once transparently before failing to `/login`.
