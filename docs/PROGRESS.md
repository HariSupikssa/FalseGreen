# FalseGreen progress (no credentials)

Current state as of 2026-12-23. Earlier milestone notes are in git history.

## Working
- Python engine: resumable Docker mutation sweep, differential validation, ledger-backed report.
- Omega crew: Scout, Triage, Author (Tirion), Verifier, Gate, Reporter (`omega/src/crew.ts`).
- SonarQube Cloud quality gate passes on `HariSupikssa/FalseGreen` `main`.

## night-1 (python-humanize/humanize @ 064703f)
- 317 mutants: 269 killed by the existing suite, 48 survived.
- Of the 48: 27 now killed by a new verified test, 11 judged equivalent by the triage model,
  10 unresolved (8 `NEEDS_HUMAN`, 2 `NEEDS_TEST`).
- About 1.85 h active in two sessions. It is not a 6-hour run.
- Log, report and patches: `run-evidence` branch.

## Known limits
- Triage can call an equivalent mutant killable. Five `precisedelta` carry mutants
  (`246f8d1f`, `bf399995`, `d58879cd`, `d7d0738f`, `78ff7ab7`) gave identical output on every boundary input
  tried (16,000+ each): the negative value they create is never printed. No test was accepted for them.
- The SonarQube gate on the patched target is `unscanned` until `SONAR_PROJECT_KEY_TARGET` is set.
- Model spend is not recorded (`not tracked` in the report).
- `shift_done.hours` in the run log is wall-clock since the first start, including stopped time;
  `tools/evidence_status.py` reports active time separately.
