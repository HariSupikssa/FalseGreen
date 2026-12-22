# FalseGreen

**Your tests passed. But would they have caught the bug?**

Overnight mutation-testing: a TypeScript Omega crew orchestrates a
deterministic Python engine that mutates business logic, runs pytest per
mutant in Docker, and delegates regression-test authoring to a headless
Tirion worker. Deliverable: a test-only patch plus a morning report.

**Phase B verified live (local Docker); Phase C offline path verified, live gated.**
Omega `falsegreen-batch-v1` runs real pytest jobs through the Python engine
and ledger, then hands structured survivors to review. See
[Phase B/C notes](docs/phase-b-c.md). Phase A.1 compile-only diagnostic is
preserved under `omega/dist/main.js diagnostic|status|resume|history`.

## Windows setup

1. Node.js >= 22.18 (`node --version`), via `npm.cmd` (execution policy
   blocks `npm.ps1`).
2. Python 3.12: `py -3.12 -m venv .venv`, then
   `.\.venv\Scripts\python.exe -m pip install -e ./engine`.
3. Install locked Node dependencies once: `npm.cmd --prefix omega ci`.
4. Docker Desktop (Linux containers) is for the separate engine demonstration.
   No Docker, provider keys or Tirion login are needed for the diagnostic.

## Real mutation batch (PowerShell, Docker required)

```powershell
npm.cmd --prefix omega run build
node omega/dist/execution.js run b-shop-<unique> sample
node omega/dist/execution.js status b-shop-<unique>
node omega/dist/execution.js report b-shop-<unique>
node omega/dist/review-cli.js b-shop-<unique>  # preflight, 0 provider calls
```

Verified: `b-shop-1222b` (18/18 jobs, 10 killed / 5 survived, R1 survived),
`b-humanize-1222c` (8/8 jobs, 3 killed / 2 survived, mid-mutation SIGKILL
recovered with no duplicate completions). Full evidence and kill timestamps
are in [Phase B/C notes](docs/phase-b-c.md). Live triage/authoring stays
gated behind `--approved-live`, positive caps and an absolute Tirion binary.

## Pull the plug on Omega (PowerShell)

From the repository root, use a **new ID** for each demonstration:

```powershell
npm.cmd --prefix omega run build
$id = 'judge-' + [guid]::NewGuid().ToString('N')
node omega/tests/pull-plug.mjs $id
node omega/dist/main.js status $id
node omega/dist/main.js resume $id
node omega/dist/main.js history $id
node omega/dist/main.js status $id
```

The helper force-kills only its own uninterrupted diagnostic child after
`discover` is durable. It waits for exit and leaves the run interrupted.
Look for `check` next, the **same mutation ID** on resume, three skipped
steps, then `succeeded` with `testsExecuted: 0` (compile only). Another
`resume` must fail with `Run already completed`. Do not remove lock files.
See [crash recovery](docs/crash-recovery.md) for a manual two-terminal kill,
the evidence checks, verified results and limits.

## Commands (verified against this tree)

- Schema smoke: `node tools/offline-verify.mjs`
- TS function tests: `npm --prefix omega test` (pretest builds `dist/`)
- TS typecheck + build: `npm --prefix omega run typecheck` / `run build`
- Uninterrupted diagnostic: `node omega/dist/main.js diagnostic <new-id>`
- Controlled debugging breakpoint: `node omega/dist/main.js run-paused <new-id>`
  (alias `start`), then `node omega/dist/main.js resume <same-id>`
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
