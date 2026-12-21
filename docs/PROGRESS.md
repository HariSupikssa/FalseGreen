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
