# FalseGreen

**Your tests passed. But would they have caught the bug?**

Overnight mutation-testing: a TypeScript Omega crew orchestrates a
deterministic Python engine that mutates business logic, runs pytest per
mutant in Docker, and delegates regression-test authoring to a headless
Tirion worker. Deliverable: a test-only patch plus a morning report.

Revision 2 prototype (M0 + M1 repair). One worktree, sequential milestones.

## Windows setup

1. Node.js >= 22.18 (`node --version`), via `npm.cmd` (execution policy
   blocks `npm.ps1`).
2. Python 3.12 (`py --version`), then `python -m venv .venv`,
   `pip install -e ./engine`.
3. Docker Desktop running (Linux containers).
4. `tirion --version` (0.5.x), `GEMINI_API_KEY` in `.env` (copy `.env.example`).

## Commands (verified against this tree)

- Schema smoke: `node tools/offline-verify.mjs`
- TS function tests: `npm --prefix omega test`
- TS typecheck + build: `npm --prefix omega run typecheck` / `run build`
- Engine + fixture tests: `python -m pytest engine/tests fixtures -q`
- Engine CLI: `falsegreen mutate fixtures/sample_shop/spec.md fixtures/sample_shop/shop.py`
- Full run / resume / report: `falsegreen run <repo>` / `falsegreen resume <id>`
  / `falsegreen report <id>` — currently return typed `blocked` (exit 3)
  until Python 3.12 + Docker exist. Never fake-passes.

## Live gates

Live probes run only with keys + positive per-provider caps in `.env`.
Otherwise they are recorded BLOCKED in `docs/m0-m1-status.md`. Offline
success is partial. Provider caps default to 0 (disabled).

## Layout

`omega/` TS crew · `engine/falsegreen/` deterministic Python · `fixtures/`
bundled sample · `schemas/` CLI + worker contracts · `runs/` sanitized logs.
No secrets are committed.

## License

FalseGreen is released under the [MIT License](LICENSE).
