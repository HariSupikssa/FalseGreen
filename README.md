# FalseGreen

**Your tests passed. But would they have caught the bug?**

FalseGreen runs mutation tests overnight. It changes one expression at a time
(for example, `>=` to `>`), runs pytest in Docker, and looks for changes that
the suite misses. A survivor is a question, not proof of a bug. The crew uses
code evidence to propose a test or flag the case for human review.

Built for WeMakeDevs **Night Shift** with **Tirion**, **Omega** and **SonarQube Cloud**.

**[Watch the team demo](https://github.com/HariSupikssa/FalseGreen/blob/run-evidence/demo-2.mp4)** · **[Replay the dashboard](https://harisupikssa.github.io/FalseGreen/dashboard.html)** · **[Inspect the logs and patches](https://github.com/HariSupikssa/FalseGreen/tree/run-evidence)**

The video shows Tirion building the [dashboard](dashboard/index.html), the crew
running, a mid-mutant kill and recovery. Waits are shortened. There is also an
[earlier terminal demo](https://github.com/HariSupikssa/FalseGreen/blob/run-evidence/demo.mp4).

## What happened on Humanize

The `night-1` sweep ran 317 mutations on `python-humanize/humanize` at `064703f`.
The original suite caught 269. Of 48 survivors, 27 were caught by verified new
tests, 11 were judged equivalent by the model, and 10 remained unresolved.
The project [passed SonarCloud on main at 816b8f5](https://github.com/dhanush-sathish/FalseGreen/runs/158764733576).
That is not a gate result for the patched target.

**Duration:** 1.85 hours active across two sessions, 4.26 hours stopped. The
6.11-hour elapsed span is **not** six continuous hours unattended. See
[progress and limitations](docs/PROGRESS.md).

## The night crew

1. **Scout** runs the baseline and isolated Docker mutation sweep. SQLite stores task receipts.
2. **Triage** uses an Omega agent to classify survivors from code. Uncertainty goes to `needs_human`.
3. **Author** asks headless Tirion for a test-only change in a disposable copy.
4. **Verifier** checks the original, the mutant, three repeats and the full suite.
5. **Gate** reports `unscanned` when the patched target lacks a separate Sonar project.
6. **Reporter** combines ledger numbers with an Omega narrative in the morning report.

## Run the night crew (Linux or WSL2)

Use Node 22.18+, Python 3.12, Docker and an authenticated Tirion installation.
Set `LLM_API_KEY` for your OpenAI-compatible endpoint (default: Meta Model API),
`TIRION_BIN` for your installed worker and `FG_BIN` if your venv differs. The
night crew can incur model charges. Only run against authorized targets.

```sh
cp .env.example .env  # configure locally; do not commit
python3.12 -m venv ~/fgvenv
~/fgvenv/bin/pip install -e ./engine
npm --prefix omega ci
docker build -f engine/docker/Dockerfile.target -t falsegreen/target-py312:local engine/docker
git clone https://github.com/python-humanize/humanize ~/targets/humanize
git -C ~/targets/humanize checkout 064703f
echo '__version__ = "0.0.0"' > ~/targets/humanize/src/humanize/_version.py
sh tools/run-night.sh night-1
```

Rerun with the same ID to recover: unfinished work returns to pending, completed
mutants are skipped and interruptions appear in the report. Output goes to
`runs/<id>/run.log`, `ledger.db`, `patches/*.patch` and `morning-report.md`.
`FG_MIN_RUNTIME_HOURS` can keep the crew watching upstream; idle checks are
logged separately. See the [server guide](docs/run-on-ec2.md).

## Keyless pull-the-plug check (PowerShell)

From the repository root, with Python 3.12 and Node 22.18+:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ./engine
npm.cmd --prefix omega ci
npm.cmd --prefix omega run build
$id = 'judge-' + [guid]::NewGuid().ToString('N')
node omega/tests/pull-plug.mjs $id
node omega/dist/main.js status $id
node omega/dist/main.js resume $id
node omega/dist/main.js history $id
```

The helper kills only its own diagnostic child after durable discovery. Expect
`check` next, the same mutation ID, three skipped steps, and `testsExecuted: 0`.
This is a compile-only diagnostic, not a pytest run. A second resume is refused.
See [crash recovery](docs/crash-recovery.md) for the evidence and limits.

## Separate Docker batch and review path

With the local sample image prepared, use a new batch ID:

```powershell
$batch = 'b-shop-' + [guid]::NewGuid().ToString('N')
node omega/dist/execution.js run $batch sample
node omega/dist/execution.js status $batch
node omega/dist/execution.js report $batch
node omega/dist/review-cli.js $batch  # preflight only, no provider calls
```

[Phase B/C notes](docs/phase-b-c.md) cover the real Docker batches, including
recovery during a running container, and the offline-only Gemini review probe.
That separate review path requires explicit live approval and positive caps.

## Checks and attribution

Run `npm --prefix omega run typecheck`, `npm --prefix omega test` (builds first),
`python -m pytest engine/tests fixtures` and `node tools/offline-verify.mjs`.
Tirion was used for development, dashboard work and test authoring. Claude Code
also wrote a large part of the sweep, validator and crew. The night crew does
not track model spend; its report says `not tracked`, not zero.

Released under the [MIT License](LICENSE).
