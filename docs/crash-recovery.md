# Phase A.1 — force-stop and recover an Omega diagnostic

This is a **process-death** test of the Sample Shop diagnostic. Omega 1.5.0
runs its real graph, two `echo` agents and two local Python tools. Discovery
returns 15 mutation sites. `check` applies and compiles the selected mutation
in memory. `testsExecuted: 0` is intentional: this path does **not** run
pytest, Docker, a paid model or an overnight workload.

## Try it from the repository root

Use Node >=22.18, Python **3.12** in the repository `.venv`, and the locked
Omega dependencies (`npm.cmd --prefix omega ci` for a new checkout). No keys
or Docker daemon are needed. In PowerShell:

```powershell
npm.cmd --prefix omega run build
$id = 'judge-' + [guid]::NewGuid().ToString('N')
node omega/tests/pull-plug.mjs $id
node omega/dist/main.js status $id
node omega/dist/main.js resume $id
node omega/dist/main.js history $id
node omega/dist/main.js status $id
node omega/dist/main.js resume $id  # expected exit 1: Run already completed
```

The helper launches `diagnostic` in its own Node child. A **test-only**
rendezvous holds the child after the real discovery checkpoint and before
`check`. It does not ask Omega to pause, invent a receipt or close the run.
The parent inspects the live state, force-kills only its own child and waits
for exit. On Windows Node uses forced process termination; on POSIX it uses
SIGKILL. The helper prints the PID, pre-kill snapshot and exit information;
it does **not** resume. The next command starts a separate process.

To do the kill yourself, instead of the helper run
`node omega/tests/crash-worker.mjs discover diagnostic $id` in terminal A.
Keep stdin open. At `READY discover <pid>`, use terminal B to run
`node omega/dist/main.js status <id>` and confirm `active: true`, then
`Stop-Process -Id <pid> -Force` (POSIX: `kill -KILL <pid>`) **only for that
new child**. Wait for terminal A to return, then run the status/resume/history
commands above using that same ID. Never kill by process name.

For normal execution use `node omega/dist/main.js diagnostic <fresh-id>`.
For debugging only, `node omega/dist/main.js run-paused <another-id>`
(alias `start`) returns `waiting` and releases ownership normally. This is
**not** crash evidence. Use `resume` with the same ID in either case.

## What to verify

- Before termination: `running`, `active: true`, `lastCompletedStep: discover`,
  `currentStep: check`. After termination: `interrupted`, `active: false`,
  same checkpoint and mutation. `status` lists completed and remaining nodes.
- On resume, the same `runId` and workflow definition get a new Omega
  invocation. `recovery` records the original checkpoint, UTC start, skipped
  nodes (`intake`, `supervisor-step`, `discover`) and elapsed milliseconds.
  `history` lists attempts; a killed attempt has no invented end time.
- At completion: `succeeded`, `compiled: true`, the same mutation ID,
  `lastCompletedStep: report-step`, no remaining work. The last command
  deliberately fails. It must not change the finished checkpoint or rerun tools.
- Inspect only the necessary fields of the private artifacts:

```powershell
$dir = "omega/runs/$id"
Get-Content "$dir/dispatch.log" | ForEach-Object { $_ | ConvertFrom-Json } |
  Where-Object kind -In 'engine.discovered','recovery.started','engine.compiled','diagnostic.result' |
  Select-Object ts,pid,kind,mutationId,checkpointId,skipped,recoveryMs
Get-Content "$dir/tool-journal.jsonl" | ForEach-Object { $_ | ConvertFrom-Json } |
  Where-Object status -EQ 'succeeded' |
  ForEach-Object { $_.input.nodeId + ': ' + $_.result.mutationId }
```

Expect one discovery and one compile, and one successful Omega receipt for
each. `omega-checkpoint.json` is replaced at each publication; `dispatch.log`
retains the earlier checkpoint IDs and hashes. Run directories are Git-ignored.

## Failure and fix

The old exclusive `active.lock` file survived a forced exit because the
worker never entered its `finally` block. A planned breakpoint **did** enter
that block, hiding the bug. Existence then masqueraded as a live writer.

- **Single writer:** `DiagnosticRun` holds a `node:sqlite` `BEGIN IMMEDIATE`
  transaction on a private, permanent `writer.sqlite` for the entire run,
  including validation and repair. The database holds no work or ownership
  rows. SQLite obtains a kernel lock, refuses contention immediately, and the
  OS releases the lock on process death. No age test, PID takeover or removal
  of `active.lock` is needed. Do not delete or replace the database. Run IDs,
  directories, regular files, link counts and unexpected SQLite sidecars are
  checked. `status` and `history` probe ownership without repairing the run.
- **Publication:** flush the staged checkpoint, append and flush a
  `checkpoint.prepared` record with its SHA-256 and ID, atomically rename
  `checkpoint.pending` over `omega-checkpoint.json`, then append
  `checkpoint.saved`. Recovery finishes only the publication matching the
  latest intent, including the window after rename but before trace append.
  Unreferenced temporary files are not proof of progress.
- **Journal:** a newline commits a JSONL row. Only an unterminated suffix is
  truncated, under ownership, and the repair is logged. Complete malformed
  rows, inconsistent claims, fingerprint mismatches, missing completed
  receipts and altered checkpoints fail closed. If a process dies inside an
  SDK append, preserve its matching lock directory under an interrupted name
  after acquiring the outer lock and checking its owner against this run.
- **In-flight work:** the exact result is atomically cached in `tool-output.json`
  before the engine event and terminal journal write. A matching cache can
  finish the existing claim; Omega replays the successful receipt. A started
  claim without durable output may retry **only** the pure local diagnostic
  tool. A crash before the result becomes durable cannot prove that Python
  never ran. Do not apply this policy to paid or side-effecting tools.
- **Resume:** use the installed `AgentWorkflowRunner.resume` with the saved
  input, journal lineage and checkpoint, not a replacement orchestrator.
  Source, spec, engine, build and dependency hashes must match. Already
  completed runs, unsupported frontiers and changed inputs are refused.

## Verification — 2026-12-22, Windows

- **Red, before the fix:** `node --test omega/tests/crash.test.mjs` killed
  PID `17524` after checkpoint `workflow_checkpoint_02c812ed-20b8-462e-85e5-b6fef8003c8a`
  with `check` next. The new process exited 1: `Run is locked; refusing concurrent recovery`.
- **Green, same test:** in the final suite PID `13984` exited via SIGKILL
  after `workflow_checkpoint_9db04afe-6b8b-4377-9aa1-a6500a98139f`.
  Resume compiled `4e30d04052f46ba0` once after one discovery, then refused
  replay. The test also checked both succeeded journal receipts. The suite
  exercises a live contender, a simultaneous two-writer race, repeated kills,
  interrupted checkpoint publication on both sides of rename, torn JSONL,
  in-flight claims, a kill inside the SDK append and corrupt inputs. Test
  directories use random IDs and are removed after the child processes exit.
- Node 26.15.1: typecheck and build passed; **30/30** tests passed. Python
  3.12.10: **62/62** engine and fixture tests passed. Schema smoke: **5/5**.
  These pytest results are for validation of the repository, not the diagnostic.
- c8 12.0.0: `omega/src` **93.32% lines**, **84.77% branches**, **100% functions**;
  `recovery.ts` **94.60% lines**, **86.55% branches**. All measured JS/TS
  including the worker: **92.26% lines**. Python: **646/687 lines (94.03%)**.
  `coverage/lcov.info` includes all four production TS files; `coverage.xml`
  includes `omega_bridge.py`. These are local inputs to the unchanged Sonar
  configuration, not a remote new-code analysis or quality-gate verdict.

Reproduce the local checks in PowerShell. Use a new V8 directory per run so
an earlier test cannot contribute coverage. c8 must already be cached for
this offline command.

```powershell
npm.cmd --prefix omega run typecheck
npm.cmd --prefix omega run build
$v8 = Join-Path $PWD ('coverage/v8-' + [guid]::NewGuid().ToString('N'))
$env:NODE_V8_COVERAGE = $v8
try { npm.cmd --prefix omega test } finally { Remove-Item Env:NODE_V8_COVERAGE }
npx.cmd --offline --yes c8@12.0.0 report --temp-directory=$v8 --reporter=text --reporter=lcov --reports-dir=coverage
.\.venv\Scripts\python.exe -m pytest engine/tests fixtures -q --cov=falsegreen --cov-report=term --cov-report=xml:coverage.xml
node tools/offline-verify.mjs
git diff --check
```

## Separate local demonstration — 2026-12-22 (UTC)

Run `plug-20261222-46bdb75a`, workflow `falsegreen-sample-diagnostic-v1`.
This was a separate invocation of `pull-plug.mjs`, outside `node --test`.

1. PID **14040** discovered 15 sites; at `07:53:45.174Z` it published
   `workflow_checkpoint_302e121a-332d-4989-bdb4-05694747add4` with `check`
   pending. The helper recorded the live owner and a confirmed `SIGKILL`
   exit at `07:53:45.231Z`. A new status process reported `interrupted`,
   `active: false`, `compiled: false` and the same checkpoint.
2. PID **9768** recorded `recovery.started` at `07:54:29.354Z`, skipped
   `intake`, `supervisor-step`, `discover`, and compiled `4e30d04052f46ba0`.
   The journal has one successful `fg_discover` and one successful `fg_check`
   for that same mutation. No manual file deletion or edit took place.
3. The new invocation `workflow_run_211a89b1-a6ad-468f-964e-d83a4d5f9c9c`
   reported `succeeded` at `07:54:30.006Z`, **707 ms** from recovery invocation
   start (not downtime or Node startup), `testsExecuted: 0`. A second resume
   exited 1 with `Run already completed`. Status still showed the finished
   `workflow_checkpoint_026b1859-8f31-4033-a5ef-3ecbdfd735e3`, no remaining
   steps and exactly one recovery.

The helper's stdout was captured in `omega/runs/plug-20261222-46bdb75a-kill.json`.
In `omega/runs/plug-20261222-46bdb75a/`, see `dispatch.log` lines 16, 20, 21,
25 and 52; `tool-journal.jsonl` lines 2 and 4; and `omega-checkpoint.json`.
These local files are not included in a checkout. The commands above produce
independent evidence with new IDs and timestamps.

## Scope and limits

Use a private local filesystem with SQLite locking and atomic rename, a
single host, and the same build. Do not mix old and new writers or modify
artifacts during recovery. Hashes detect inconsistent state; they do not
protect against an attacker rewriting all evidence. A status snapshot can
race a publication; retry inspection if the checkpoint is changing. Before
the first recoverable checkpoint, start with a new ID. Process termination
is not a power-loss, network-filesystem or machine-failure guarantee.
