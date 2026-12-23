# FalseGreen progress — 2026-12-23

## Night crew

The [night crew](../omega/src/crew.ts) uses Omega for triage and reporting,
Tirion for test writing, and a Docker sweep with ledger-backed recovery.
[Main passed SonarCloud at 816b8f5](https://github.com/dhanush-sathish/FalseGreen/runs/158764733576)
after [PR #6](https://github.com/dhanush-sathish/FalseGreen/pull/6).

### night-1 · python-humanize/humanize @ 064703f

- 317 mutants: 269 killed by the existing suite and 48 survived.
- Of the 48, new tests killed 27, the model judged 11 equivalent, and 10
  remained unresolved (8 `NEEDS_HUMAN`, 2 `NEEDS_TEST`).
- The [published evidence](https://github.com/HariSupikssa/FalseGreen/tree/run-evidence)
  includes the log, report and test patches. The dashboard replays events, not a live run.
- **1.85 h active across two sessions, 4.26 h stopped.** The 6.11 h elapsed
  span is not six uninterrupted hours. `shift_done.hours` includes stopped time;
  `tools/evidence_status.py` separates it. Do not combine separate runs to claim continuity.

### Known limits

- Triage can misclassify a survivor as killable. Five `precisedelta` carry mutants
  (`246f8d1f`, `bf399995`, `d58879cd`, `d7d0738f`, `78ff7ab7`) gave identical
  output across the 16,000+ boundary inputs tried per mutant. None had a test accepted.
- The patched target's separate Sonar gate is `unscanned` without its own project.
- Night crew model spend is `not tracked`.

## Separate local proofs — 2026-12-22

- [Windows crash recovery](crash-recovery.md): after a real force-kill, a new
  process skipped three completed diagnostic steps and compiled the same mutation.
  This is not the earlier controlled breakpoint or a pytest run.
- [Phase B/C](phase-b-c.md): Sample Shop `b-shop-1222b` completed 18 jobs
  (10 killed, 5 survived); `b-humanize-1222c` completed 8 jobs, skipping six
  already completed and reattaching to the same running container after a kill.
- The separate Gemini/Tirion review path was validated offline using an author
  double, not a paid model call. `offline-double-33a6f6da5148` passed all eight
  validation stages. This does not count toward unattended runtime.

Historical milestones and superseded setup notes remain in Git history.
