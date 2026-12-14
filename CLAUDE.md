@AGENTS.md

# Claude Code Project Rules

All coding agents in this repository must strictly follow [AGENTS.md](./AGENTS.md):
- **Never start coding** without an explicit **Layer name** (or **Open Questions** reference) and an explicit execution instruction (**`ERROR [SDD_LAYER_REQUIRED]`**).
- **`/plan` or planning-only instructions cannot trigger coding**; stop and raise **`ERROR [PLAN_MODE_EXECUTION_BLOCKED]`** if execution is attempted through a plan instruction.
- Check `specs/open-questions/` for `Pending` blockers before implementing any approved layer, and implement only one layer at a time.
