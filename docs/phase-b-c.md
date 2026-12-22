# Phase B / Phase C execution notes (local, no push)

Canonical live runs (guarded runner):

- Sample Shop: `b-shop-1222b` — `COMPLETED`, 18/18 jobs, 18 attempts, 0 interruptions.
- Humanize: `b-humanize-1222c` — `COMPLETED`, 8/8 jobs, 8 attempts, 1 interruption.
- Earlier proofs `b-shop-1222a`, `b-humanize-1222a`, `b-humanize-1222b` are preserved
  under `runs/` but are superseded by the two runs above for the final verdict.

## Commands

From `FalseGreen/`:

```powershell
npm.cmd --prefix omega run build
node omega/dist/execution.js run b-shop-1222b sample
node omega/dist/execution.js status b-shop-1222b
node omega/dist/execution.js report b-shop-1222b
node omega/dist/execution.js run b-humanize-1222c humanize
node omega/tests/batch-plug.mjs b-humanize-1222c humanize  # genuine kill helper only
node omega/dist/execution.js status b-humanize-1222c     # INTERRUPTED before resume
node omega/dist/execution.js resume b-humanize-1222c
node omega/dist/execution.js report b-humanize-1222c
node omega/dist/review-cli.js b-shop-1222b  # Phase C preflight, 0 provider calls
.\.venv\Scripts\python.exe -B engine/tests/docker_validation_probe.py b-shop-1222a offline-double-33a6f6da5148
```

Live Phase C is intentionally blocked. Do not run without explicit approval:

```powershell
$env:FG_GEMINI_RUN_CAP_MICROS='<positive-int>'
$env:FG_TIRION_RUN_CAP_MICROS='<positive-int>'
node omega/dist/review-cli.js b-shop-1222b --approved-live C:\absolute\path\to\tirion.exe
```

`.env.example` ships both caps as `0` (disabled). No paid call was made here.

## Phase B verdict: VERIFIED (live Docker, local)

Workflow: `falsegreen-batch-v1` (`omega/src/batch.ts` via `omega/src/execution.ts`).
One Omega tool step per ledger job (`collect`, `baseline-1`, `baseline-2`, mutants),
then `fg_survivors` handoff to the echo `Survivor intake` agent. The transactional
Python ledger (`engine/falsegreen/batch.py` + `batch_docker.py`) is the idempotency
store; Omega checkpoints (`omega-checkpoint.json`) resume the graph without
re-executing receipted jobs. Containers are disposable, `--network none`,
`--read-only`, CPU/memory/pids bounded, `--pull never`, run-scoped labels, no
secrets, removed after each receipt commits. Reports are regenerated from the
ledger (`report.md`, `report.html`, `status.json`, `executions.jsonl`, `survivors.json`).

### B.1 Sample Shop (`b-shop-1222b`)

- `collect`: COLLECTED, 8 collected, attempt 1.
- `baseline-1`, `baseline-2`: PASSED, 8/8 passed, 0 skipped, attempt 1 each.
- 15 mutants: 10 KILLED, 5 SURVIVED, all attempt 1, no retries, no timeouts.
- R1 `4e30d04052f46ba0` (`>= 1000` to `> 1000`): SURVIVED, 8 passed, container
  `dc48e8516de02de99f0518a78986fac72c4fcb2ad352ec43180789724fc502aa`.
  The verdict came from the container result, not a hardcoded expectation.
- Other survivors: `c09af960b0eddf0e`, `77ea25604cd942d0`, `8dc7a305d412f8f5`,
  `f4112644f14cb73d` (all `needs_human`, `sonar: unscanned`).
- Evidence: `runs/b-shop-1222b/dispatch.log` (39 lines, begin through
  `workflow.completed`), `executions.jsonl`, `ledger.db`, `omega-checkpoint.json`,
  `report.md`, `report.html`, `status.json`, `survivors.json`.

### B.2 Humanize (`b-humanize-1222c`, pinned `064703fce8ba943a3d026d69e9720f1e963b5195`)

- `collect`: COLLECTED, 895 collected.
- `baseline-1`, `baseline-2`: PASSED, 747 passed, 148 skipped, 895 collected.
- 5-mutant smoke batch: 3 KILLED, 2 SURVIVED, 0 INVALID, 0 TIMEOUT, 0 INFRA,
  0 COLLECTION. Survivors `95f70c6cade0514c` (`And->Or` in `number.py`) and
  `be561ff77ad97633` (`Or->And` in `number.py`).
- Image: `sha256:3feed3c756f482ed5e28a8d238ceae6142d3f203494fca36a4e7b652ee65ee72`.
- Target tree stayed clean (`git status` clean, pinned SHA confirmed).
- Evidence: `runs/b-humanize-1222c/` same file set as above plus `kill.json`.

### B.3 Recovery (`b-humanize-1222c`)

- Original worker PID `11588` began at `2026-12-22T09:17:18.364Z`, completed 6 jobs,
  launched task `9090b462f9bdfab1` attempt 1 container
  `9118bb39458384c04a18b3dd7bb25540ebaa9a9b801047f27ab0936bacc2aa10`.
- `batch-plug.mjs` verified that exact container `running` with matching
  `falsegreen.run`/`falsegreen.task` labels, then SIGKILLed only its own child at
  `2026-12-22T09:19:02.060Z` (exit `SIGKILL`, `runs/b-humanize-1222c/kill.json`).
- Pre-resume `status` reported `INTERRUPTED`, 6 completed, 7 attempts.
- Fresh PID `1676` resumed at `2026-12-22T09:19:44.362Z`, skipped the same 6 jobs,
  reconciled the surviving container (`reconciled: true`, same container ID),
  recorded KILLED without relaunching, then ran the final job once.
- Post-recovery: 8/8 completed, 8 attempts (max attempt 1 per job, no duplicates),
  unique `step_receipts`/`executions`/`events` per step, 1 `interruptions` row.
- No labeled proof containers remain (`docker ps -a` with both run labels empty).
- Diagnostic `diagnostic` mode and `crash.test.mjs` are untouched.

## Phase C verdict: OFFLINE PATH VERIFIED, LIVE NOT VERIFIED (blocked)

Implemented: model-backed triage prompt/graph (`omega/src/review.ts`,
`review-cli.ts`), stable request IDs + reserve/settle budget with cached replay
(`engine/falsegreen/review.py`), restricted Tirion workspace + schema-checked
result (`author()`), Sample Shop validation chain (`review-validate`), R1/R5
evidence gates, invalid-evidence/unsafe-patch/timeout/budget/replay tests
(`engine/tests/test_review.py`, `omega/tests/execution.test.mjs`).

- Preflight: `node omega/dist/review-cli.js b-shop-1222b` selects recorded R1
  survivor `4e30d04052f46ba0`, returns `preflight-only`, `providerCalls: 0`.
- R1 evidence gate accepts only the exact complete `spec.md#R1` line; R5 and all
  malformed/unsupported verdicts route to `needs_human` (no fabricated survivor).
- Offline validator proof `offline-double-33a6f6da5148` (source `b-shop-1222a`,
  explicitly labeled `author: offline-double`, `livePhaseC: false`):
  `accepted`, 8/8 stages (`COLLECTED`, `PASSED`, `FAILED` at line 5 with
  `assert`, `PASSED` restored + 3 repeats, full suite 9/9), patch
  `runs/offline-double-33a6f6da5148/candidate.patch`
  (`sha256: baa3b538b25e9571f9b73a81902e38735325f915756a395b99ea839bbf743b57`),
  `sonar: unscanned`. Evidence: `validation.json`, `provenance.json`, `ledger.db`.
- Provider usage for all Phase C proofs here: `0`. No Gemini or Tirion call.
- Remaining live probe (requires separate approval, positive caps, absolute
  Tirion binary): one `google:gemini-2.5-flash` triage decision plus one
  restricted Tirion authoring, then the same Docker validation chain. Expected
  maximum cost is exactly the two caps the operator sets; unknown outcomes halt
  for manual review and are never auto-retried as paid calls.

## Validation (this tree, 2026-12-22)

- `npm.cmd --prefix omega run typecheck` / `run build`: pass.
- `npm.cmd --prefix omega test`: **34/34 pass** (tools, workflow, crash,
  execution). One earlier full-suite run showed 33/34 on the first crash test
  (`Omega node check failed`); the same test passed in isolation and the next
  full re-run passed 34/34. A later c8-wrapped re-run hit the same crash-test
  flake under repeated back-to-back full suites (`discover failed` before the
  barrier); no code changed between runs. Crash-test isolation is preserved
  (random IDs, child-only kills, dirs removed).
- `.\.venv\Scripts\python.exe -m pytest engine/tests fixtures -q`: **86 passed**.
- Python coverage: **90% total** (`coverage.xml` regenerated; `review.py` 75% on
  new gating code, all other engine files 87-100%).
- JS coverage: existing `coverage/lcov.info` preserved; Sonar paths
  (`sonar.python.coverage.reportPaths`, `sonar.javascript.lcov.reportPaths`)
  and exclusions unchanged. No gate weakened, no production file excluded.
- `node tools/offline-verify.mjs`: 5/5. `git diff --check`: clean (LF warnings only).
- Targets unmodified (`humanize-py` pinned SHA clean); no push, merge, Sonar
  change, six-hour run, or Phase D.
