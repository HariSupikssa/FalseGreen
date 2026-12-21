# FalseGreen progress (persistent; no credentials)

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
- GEMINI_API_KEY / SONAR_* / FG_* caps: NOT set in env (user: will set).
  Live Gemini triage, Tirion worker probe, Sonar scans blocked until set.
- Sonar project + event gate on main: needs published main + SonarCloud setup.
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
- User fork dhanush-sathish/humanizer @ 772ddef is blader/humanizer
  (skill repo, 1 script) - WRONG TARGET. Correct fork needed.
- Upstream benchmark (Docker, free): baseline 747 passed/148 skipped
  exit 0 (~16.1s). 320 sites (CONST165 CMP74 ARITH47 BOOL34).
  Sample 16: 14 killed, 2 survived, median 15.88s.
- Full sweep ~1.4h; pipeline total ~4.1-4.5h = SHORT of 7-8h.
  Needs operator expansion and/or second module set (no padding).
- Caps verified: GEMINI USD 5, TIRION USD 1. Keys all SET except
  SONAR_PROJECT_KEY_TARGET (empty). Sonar CI fix written locally
  (sonar-project.properties + workflows/sonar.yml), uncommitted.

## Quality gate fix (local, uncommitted)
- Coverage: Python 41 passed, 94% total (all files >=87%; symlink
  branches resolve on Linux CI). TS 16/16, tools.ts ~97%, workflow.ts ~95%.
- Security: PATH passthrough removed (absolute-bin-only contract,
  relative paths refused); assertion-free tests now use doesNotThrow.
- No gate settings touched.

## Exact next action
User forks python-humanize/humanize; sets SONAR_PROJECT_KEY_TARGET;
disables Sonar Automatic Analysis + adds GitHub secrets; approves
bounded paid probes (Gemini/Tirion) and operator expansion commit.

## Sonar diagnosis (local evidence, head 2959184)
- Check annotations: scan step exit 3 + "without SONAR_TOKEN" warning
  => repo secrets missing. Node 20 runner warnings only, non-failing.
- Scanner warning: v5 unsupported/vulnerable => workflow bumped to v6
  locally (uncommitted).
Then benchmark-on-fork SHA, live probes, launch approval.
