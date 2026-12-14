# GitHub Copilot Repository Instructions

Follow all Spec-Driven Development rules defined in `AGENTS.md`:
- **Mandatory Layer Gate (`ERROR [SDD_LAYER_REQUIRED]`)**: Do not generate or edit implementation code unless the developer explicitly names the target Layer (or Open Questions in `specs/open-questions/`) and provides an explicit execution instruction for that layer.
- **Plan-Mode Block (`ERROR [PLAN_MODE_EXECUTION_BLOCKED]`)**: Planning (`/plan`) or plan-only instructions must never trigger implementation code; raise an explicit error instead.
- **Single-Layer Scope**: Check `specs/open-questions/` before coding, implement only the single approved layer, run tests, and update `progress.md`.
