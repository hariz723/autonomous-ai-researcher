# ADR-004: Authentication, Authorization & Tenancy Architecture

- **Status:** Proposed (Layer 02 Review)
- **Date:** 2026-12-14
- **Relates to:** `NFR-05`, Role Model (`Researcher`, `Reviewer`, `Administrator`), `OQ-01`, `OQ-02`

## Context
The platform requires clear security boundaries around research runs, uploaded documents, HITL report approvals, and administrative configuration, while also supporting smooth local developer workflows.

## Decision
1. **JWT Bearer Authentication + RBAC Core**:
   - Implement JWT access tokens (short-lived, e.g., 15–30 min) and refresh tokens (HTTP-only cookie or rotated token stored hashed in PostgreSQL) with Argon2 password hashing.
   - Enforce Role-Based Access Control (RBAC) via FastAPI dependencies (`require_role(...)`) supporting `researcher`, `reviewer`, and `admin` roles.
   - Every user-owned resource (`research_runs`, `documents`, `knowledge_entries`) carries `owner_id` and `workspace_id` for tenant/owner isolation.
2. **Configurable Auth Mode for Local Single-User Mode**:
   - Default production/staging mode: `AUTH_MODE=jwt` (strict authentication and ownership/role checks).
   - Optional local development convenience: `AUTH_MODE=local_single_user` (auto-binds requests to a seeded local admin/researcher profile only when explicitly enabled in non-production environment configuration).
3. **Configurable Self-Approval Policy**:
   - Environment/policy flag `ALLOW_SELF_APPROVAL` (default `true` for solo/small teams, `false` in strict governance mode requiring a distinct `reviewer` or `admin` to approve).

## Consequences
- **Positive**: Production-grade security by default without blocking local single-user experimentation; clean tenant-filtering hooks propagated all the way into Qdrant metadata queries.
- **Negative**: Adds auth endpoints, token rotation logic, and UI login/session handling early in implementation.
