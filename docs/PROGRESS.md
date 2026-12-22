# FalseGreen progress (persistent; no credentials)

Entries below are chronological snapshots. The dated Phase A.1 entry at the
end supersedes earlier blocker lists, test totals and next actions. In
particular, `run-paused` and Phase A's `start` were controlled pauses, not
proof of recovery after process death.

## Completed milestones
- Phase 0 Rev1 + Rev2 architecture (approved).
- M0/M1 scaffold committed+pushed: `12e4d8b` on `worktree-1`.
- Starter patch + Ledger/Report patch applied once each.
- Toolchain (user approved): Python 3.12.10, Node 26.15.1, Docker 29.7.2 linux.
- venv `.venv`, engine installed; `omega/package-lock.json` generated.
- REAL Docker M1 slice accepted (run-94c6649ac47f).
- REAL Omega crew executed keyless (omega-crew-1): supervisor -> triage,
  checkpoints persisted, dispatch trace complete.

## Verified commands and exit codes
- `node tools/offline-verify.mjs` 5/5 exit 0
- `node --experimental-strip-types --test omega/tests/tools.test.mjs` 7/7 exit 0
- `npm.cmd test` (omega) 7/7; `npm.cmd run typecheck` exit 0; `npm.cmd run build` exit 0
- `.venv/Scripts/python -m pytest engine/tests -q` 23 passed exit 0
- `.venv/Scripts/python -m pytest fixtures -q` 8 passed (host; Docker is the spec path)
- `falsegreen mutate ...` exit 0: 15 sites, R1 GtE->Gt present
- `docker build -t falsegreen/sample-py312:local` exit 0
  (base python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14)
- `falsegreen demo-run` exit 0: baselines passed x2, R1 SURVIVED,
  candidate original passed / mutant failed / repeats 3x passed / full passed
  -> ACCEPTED, report at runs/run-94c6649ac47f/report.md

## Blocked external dependencies
- Paid Gemini triage and Tirion probes require separate approval.
- GitHub reports a neutral SonarCloud check on main `7326384`; not evidence of a passing gate.
- Qualifying 6h run: needs authorized target + launch approval (not started).

## Outstanding defects / gaps
- Crew uses keyless echo models until Gemini key+cap exist (labelled).
- Crew tool-step wiring to engine CLI not yet added (demo-run covers engine path).
- Crash/resume: checkpoint resume API wired (`resumeCrew`), kill test pending.
- Morning report HTML renderer exists; demo report is Markdown.

## Evidence artifacts
- runs/run-94c6649ac47f/ (result.json, report.md, candidate.patch, ledger.db)
- omega/runs/omega-crew-1/ (omega-checkpoint.json, dispatch.log)

## Recovery proof (Phase 5, done)
- `node dist/main.js run-paused killtest-3` paused after supervisor-step
  at a persisted checkpoint; fresh-process `node dist/main.js resume killtest-3`
  exit 0. Dispatch trace: supervisor finished exactly 1x, triage+report
  finished via resume. HTML report rendered from demo ledger (506 bytes).

## Humanize benchmark (upstream python-humanize/humanize @ 064703f)
- GitHub confirmed `dhanush-sathish/humanizer` at `772ddef05eaca885ea74a24eb3ff56c96a200a3b`
  is a fork of `blader/humanizer`, not the Python package. `gh api repos/dhanush-sathish/humanize`
  returned 404 (exit 1). Do not attribute upstream measurements to the fork.
- Upstream benchmark (Docker, free): baseline 747 passed/148 skipped
  exit 0 (~16.1s). 320 sites (CONST165 CMP74 ARITH47 BOOL34).
  Sample 16: 14 killed, 2 survived, median 15.88s.
- Full sweep ~1.4h; pipeline total ~4.1-4.5h = SHORT of 7-8h.
  Needs operator expansion and/or second module set (no padding).
- Last verified caps: Gemini USD 5, Tirion USD 1. SONAR_PROJECT_KEY_TARGET was empty.

## Current milestone: PR #1 quality gate
- `41afd4e` added coverage and hardened the Tirion adapter. `700ab86` fixed
  dependency order in `.github/workflows/{ci,sonar}.yml` using the committed lockfile.
- [PR #1](https://github.com/dhanush-sathish/FalseGreen/pull/1): 10 passed, 1 failed.
  `gh api repos/dhanush-sathish/FalseGreen/commits/700ab860ecfb4295aedd8d0d9f07b193acd8ca39/check-runs`
  (exit 0): SonarCloud failed only on new-code reliability C (A required).
- Local fix in `engine/tests/test_cli.py`: replace a self-comparison with SHA-256
  of known input bytes, covering both CRLF and LF content at the same path.
- `.\.venv\Scripts\python.exe -m pytest engine/tests -q --cov=falsegreen --cov-report=term`
  (exit 0): 42 passed, 94% local engine coverage. `git diff --check` exited 0.
  No gate changes. The new test has not been scanned remotely.

## Exact next action
After fresh publication approval, review and push the test fix to `worktree-1` and
verify the new SHA's SonarCloud verdict before considering any merge. Separately,
confirm an accessible fork of `python-humanize/humanize` and pin it before target setup.
Paid probes and the qualifying run remain on hold.

## Phase A — Omega orchestration + recovery (implemented locally, unpushed)
- Real `AgentWorkflowRunner` crew: supervisor/triage echo agents, `fg_discover` /
  `fg_check` tools calling the existing `mutate.generate` / `mutate.apply_one`
  in-memory through `engine/falsegreen/omega_bridge.py` (no pytest execution).
- One runner factory for start+resume; atomic checkpoints every superstep;
  per-run file tool journal; `dispatch.log` carries run/worker/mutation/status/
  duration/checkpoint/recovery fields. Completed-run and stale-input resumes refused.
- `npm.cmd --prefix omega run typecheck` exit 0; `npm.cmd --prefix omega test`
  exit 0: 19/19 (incl. fresh-process discover-15-once, resume-same-key,
  duplicate-refusal, changed-input, lock and malformed-checkpoint cases).
- `.\.venv\Scripts\python.exe -m pytest engine/tests fixtures -q`
  exit 0: 62 passed, 94% engine coverage (`omega_bridge.py` 96%).
- `node tools/offline-verify.mjs` 5/5 exit 0; `git diff --check` exit 0.
- c8 (cached 12.0.0): TS 92.42% overall; every new file >=90%.
- Evidence: `omega/runs/phase-a-smoke-01/` (checkpoint, dispatch.log,
  tool-journal.jsonl). Echo-only; no providers, no push, no overnight run.

## 2026-12-22 — Phase A.1: genuine process-death recovery (local)

- Reproduced the stale `active.lock` with a forced exit after discovery:
  PID 17524 died; the next process returned `Run is locked; refusing concurrent recovery`.
  A controlled `start` / `run-paused` exited normally and missed this failure.
- Replaced existence-based ownership with a per-run SQLite transaction.
  Recovery reconciles prepared/published checkpoints, torn log tails, SDK
  claims and durable results before handing the checkpoint back to Omega.
  No manual lock deletion. Added `status`, `history` and a force-kill helper.
- `npm.cmd --prefix omega run typecheck` and `run build` passed. `npm.cmd
  --prefix omega test`: 30 passed, including the same forced-kill regression,
  active-owner exclusion, racing resumes, repeated kills, interrupted writes
  and corruption checks. Engine + fixture pytest: 62 passed. Schema checks: 5/5.
- Local coverage: c8 `omega/src` 93.32% lines / 84.77% branches; `recovery.ts`
  94.60% lines. Python 94.03%. Gate configuration untouched. The earlier
  recorded `main` gate pass at `5d6db2b` is historical; the cached `origin/main`
  still points there. No fresh GitHub or Sonar query was made offline.
- Separate Windows proof `plug-20261222-46bdb75a`: PID 14040 exited SIGKILL
  after discovery. PID 9768 skipped `intake`, `supervisor-step`, `discover`,
  compiled the same `4e30d04052f46ba0` exactly once and succeeded (707 ms).
  Second resume refused (exit 1). Local evidence: `omega/runs/plug-20261222-46bdb75a-kill.json`
  and `omega/runs/plug-20261222-46bdb75a/` (trace, journal, final checkpoint).
- [Judge instructions, before/after evidence and limitations](crash-recovery.md).
  Compile-only, echo-only. No provider calls, publication, merge or qualifying run.

## 2026-12-22 — Phase B verified live; Phase C offline verified, live gated (local)

- Phase B workflow `falsegreen-batch-v1` (`omega/src/batch.ts`, `execution.ts`;
  engine `batch.py`, `batch_docker.py`): one Omega tool step per ledger job,
  `fg_survivors` handoff to echo Survivor intake, ledger-backed resume.
- `b-shop-1222b` COMPLETED: collect 8, baselines 8/8 x2, 15 mutants
  (10 KILLED, 5 SURVIVED), 18 attempts, 0 interruptions. R1 `4e30d04052f46ba0`
  (`>= 1000` to `> 1000`) SURVIVED by container result, never hardcoded.
- `b-humanize-1222c` COMPLETED at pinned `064703fce8ba943a3d026d69e9720f1e963b5195`:
  collect 895, baselines 747 passed/148 skipped x2, 5-mutant smoke
  (3 KILLED, 2 SURVIVED), 8 attempts, 1 interruption. Survivors `95f70c6cade0514c`,
  `be561ff77ad97633`. Target clean; no residual labeled containers.
- Recovery: PID 11588 SIGKILLed at 09:19:02.060Z during `9090b462f9bdfab1`;
  PID 1676 resumed at 09:19:44.362Z, skipped 6/6, reconciled the same container,
  finished 8/8 with max attempt 1 and unique receipts. Evidence under
  `runs/b-shop-1222b/` and `runs/b-humanize-1222c/` (`dispatch.log`,
  `executions.jsonl`, `ledger.db`, `omega-checkpoint.json`, `report.md/html`,
  `status.json`, `survivors.json`, `kill.json` for Humanize).
- Phase C: triage/author/validate path implemented (`omega/src/review.ts`,
  `review-cli.ts`; `engine/falsegreen/review.py`). Preflight selects recorded R1
  with 0 provider calls. Offline validator proof `offline-double-33a6f6da5148`
  ACCEPTED (8/8 stages, patch sha256 `baa3b538...`, sonar unscanned).
  Live Gemini+Tirion proof NOT run: requires separate approval, positive
  `FG_*_RUN_CAP_MICROS` and absolute Tirion binary (`.env.example` caps are 0).
  Provider usage here: 0.
- Checks: typecheck/build pass; Omega 34/34 (after one transient crash-test
  failure that passed in isolation and on re-run); Python 86 passed, 90% total;
  offline-verify 5/5; `git diff --check` clean. Sonar settings untouched.
- [Phase B/C commands, evidence and blockers](phase-b-c.md). Local only:
  no push, merge, Sonar change, target modification, Phase D or 6h run.
