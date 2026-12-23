# FalseGreen morning report — run demo-2

- Mutations: 27
- Killed: 26
- Survived: 0
- Needs human: 0
- Killed by a new test: 1
- Awaiting a test: 0
- Equivalent (no test possible): 0
- Inconclusive: 0
- Candidate tests accepted: 1
- Candidate tests rejected: 0
- Interruptions: 1
  - 2026-12-23T16:33:42+00:00: reclaimed 1 in-flight task(s) after restart
- SonarQube gate on the patched target: unscanned
- Model spend charged (micros): not tracked

Next human action: review NEEDS_HUMAN rows and the test-only patch.

## Overnight summary

**FalseGreen morning report — demo-2**

**Ran:** 27 mutations; 1 candidate test generated.

**Found:** 26 killed, 1 reported killed by new test, 0 survived, 0 inconclusive, 0 equivalent, 0 awaiting a test, 0 needs human. Candidate tests: 1 accepted, 0 rejected.

**Caveats:** 1 interruption — 2026-12-23T16:33:42+00:00, reclaimed 1 in-flight task after restart. Outcomes as listed don't clearly reconcile to all 27, so completeness is not proven. SonarQube gate on patched target: unscanned. Model spend: not tracked.

**Needs approval:** Review the test-only patch with the accepted test. No NEEDS_HUMAN rows to review.
