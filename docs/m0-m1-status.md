# M0 / M1 status (repair pass)

> Historical snapshot. The original toolchain, Docker and Sonar blockers below
> are not a current status check. Phase A's fresh-process test used a planned
> pause, not a forced kill. See [Phase A.1](crash-recovery.md),
> [Phase B/C](phase-b-c.md) and the [dated progress log](PROGRESS.md)
> for the later verification.

| # | Check | Result | Evidence |
|---|-------|--------|----------|
| M0.1 | Node/npm/Git toolchain | PARTIAL — Node v22.14.0 < required 22.18; npm 11.6.0 ok; git ok; **no Python installed**; Docker client 29.7.2, daemon stopped (user: wait) | shell probes |
| M0.2 | Omega npm views + pins | PASS — `@future-agi/omega-core`, `omega-sdk`, `omega-memory` all **1.5.0**, engines `node >=22.18.0`; pinned in `omega/package.json` | npm view output |
| M0.3 | Keyless Omega 2-step + kill/resume | PASS (Phase A, local) — real `AgentWorkflowRunner` on locked 1.5.0 packages; 15 sample sites discovered once, fresh-process resume compiled the same key; duplicate/changed-input resumes refused; 19/19 Node tests | `omega/src/workflow.ts`, `omega/src/recovery.ts`, `engine/falsegreen/omega_bridge.py` |
| M0.4 | Docker isolated pytest job | BLOCKED — daemon stopped. Runner argv (network none, labels, caps) implemented, unexecuted | `engine/falsegreen/docker_runner.py` |
| M0.5 | Tirion headless probe | OFFLINE-PASS — argv vs real functions tested (5/5); bounded `runTirion` subprocess added; live probe needs caps + keys | `omega/tests/tools.test.mjs` 5/5, schema-smoke 5/5 |
| M0.6 | Gemini via Omega | BLOCKED — needs M0.3 + key + positive cap. Evidence verifier vs pinned spec implemented | `engine/falsegreen/evidence.py` |
| M0.7 | Sonar feasibility | BLOCKED — needs project + token. Adapter honestly returns `unscanned` only | `omega/src/tools.ts` |
| M0.8 | Cost visibility | PARTIAL — budget reserve + zero-cap-block implemented in ledger; no live numbers yet | `engine/falsegreen/ledger.py` |
| M1 | Vertical slice | REPAIRED, UNEXECUTED — validate/mutate/patchutil/ledger/cli defects fixed; Python tests written but **cannot run without Python 3.12**; e2e blocked on Docker | this file |

Repairs this pass: validate.py (decorator_list, structural imports),
mutate.py (full spans + op-index, bool exclusion, apply_one compile-check),
patchutil.py (lstat-before-open, schema filename, binary/symlink rejection,
patch builder), ledger.py (step_key UNIQUE, atomic claim/complete, budget
reserve), tools.ts (strict boundary, runTirion, schema-retries 0),
cli.py (real handlers, typed blocked exit 3, falsegreen entry point),
pyproject ([build-system], console script).

Offline build pass: supplied ledger/report patch applied (git apply
--check exit 0); event hash chain + parameterized report counts;
Docker collect/execute separated with pytest-exit classifier + fake
launcher tests; stale-record digest + shallow-AST one-change proof;
evidence bound to spec rule sections; budgets require exactly one
PROJECT + one RUN scope; labelled simulation in engine/falsegreen/simulate.py.
Node checks executed: schema-smoke 5/5, TS production tests 7/7.
Python tests updated, UNEXECUTED (no Python 3.12).

Machine changes still needed (user action): Python 3.12, Node >=22.18,
Docker Desktop start. No commits. No model spend.
