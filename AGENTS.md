---
description: Strict Spec-Driven Development (SDD) Layer & Plan Execution Gate for all coding agents in this workspace.
---

# Project Agent Rules: SDD Layer & Execution Gate

Every coding agent operating in this repository MUST obey these rules without exception before creating or editing any implementation code.

## 1. Mandatory Layer Name or Open Questions Gate

- **No coding agent may start writing implementation code** unless the developer explicitly names:
  1. The target **Layer** (e.g., `Layer 01`–`Layer 10` or `Phase 1`–`Phase 8` in `specs/implementation-plan.md`), **OR**
  2. Specific **Open Questions** (`specs/open-questions/`) to resolve/update.
- The developer **must call the layer name first and then provide the explicit instruction** for that layer.
- **On Violation**: If a coding request does not explicitly name the target layer (or open questions), **DO NOT write any code**. Immediately stop and raise an explicit gate error:
  > **ERROR [SDD_LAYER_REQUIRED]:** Cannot start coding without an explicit Layer name (or Open Questions reference) and an execution instruction. Specify the target layer (e.g., `Layer 02` / `Phase 2`) and confirm its instructions first.

## 2. Planning Instructions (`/plan`) Cannot Trigger Coding

- If the developer issues a **`/plan`** instruction or a planning-only request:
  - **Only** research, create, or update the specification/plan artifact and wait for explicit approval.
  - **Never** treat a `/plan` instruction (or answering open questions alone without explicit implementation approval) as authorization to start writing application code.
- **On Violation**: If someone attempts to start or force implementation through a `/plan` instruction (instead of an explicit layer-execution instruction after plan approval), **DO NOT write any code**. Stop immediately and raise an explicit gate error:
  > **ERROR [PLAN_MODE_EXECUTION_BLOCKED]:** A `/plan` instruction cannot be used to start coding. Planning only creates/reviews specifications. To begin implementation, explicitly name the approved Layer (e.g., `Phase 2`) and give an explicit execution instruction without `/plan`.

## 3. Open Questions Pre-Check

- Before implementing any explicitly named Layer/Phase, check `specs/open-questions/` (`README.md`, `phase-01-foundation-questions.md`, `product-and-architecture-questions.md`).
- If any open question required for that Layer is still `Pending`, **do not guess or assume defaults**—stop, present the options from `specs/open-questions/`, and wait for the developer's selection.

## 4. Single-Layer Scope & Verification Discipline

- Implement **only** the single explicitly named and approved Layer/Phase. Never advance automatically to the next Layer.
- Run all required linters, type checks, and tests (`ruff`, `mypy`, `pytest`, etc.) after completing the layer, report exact observed results, and update `progress.md`.
