# FalseGreen

**Your tests passed. But would they have caught the bug?**

FalseGreen is a night crew that finds the bugs your green CI cannot see. It mutates real code
(`>=` becomes `>`, `+` becomes `-`, a constant moves by one), runs your test suite against each
mutant in Docker, and every mutant that **survives** is a proven blind spot: the tests stayed green
while the behaviour was wrong. By morning it has written the missing regression tests and
verified each one.

Built for the WeMakeDevs **Night Shift** hackathon with **Tirion** (build + test-writing worker),
**Omega** (agents) and **SonarQube Cloud** (quality gate).

**[Watch the demo](https://github.com/HariSupikssa/FalseGreen/blob/run-evidence/demo-2.mp4)** · **[Open the dashboard](https://harisupikssa.github.io/FalseGreen/dashboard.html)**

The dashboard ([dashboard/index.html](dashboard/index.html), written by Tirion) replays a run from its real log. In the video, Tirion
builds it, then the crew runs, is killed mid-mutant and resumes. Waits are shortened. An earlier
terminal-only demo is [here](https://github.com/HariSupikssa/FalseGreen/blob/run-evidence/demo.mp4).

## The crew

| Role | Runs on | Job |
|------|---------|-----|
| Scout | Python engine + Docker (no network) | Sweep every mutant, one ledger task each; resumable |
| Triage | Omega agent (Meta Model API) | Judge each survivor from the cited code; unsure becomes `needs_human` |
| Author | **Tirion** headless worker | Write a regression test, test files only |
| Verifier | Python engine + Docker | Accept a test only if it passes on the original, **fails on the mutant**, is stable over 3 repeats and keeps the full suite green |
| Gate | SonarQube Cloud | Nothing is "ready" until the gate passes; otherwise reported as `unscanned` |
| Reporter | Omega agent | Honest morning report, numbers straight from the ledger |

Roles hand work to each other **through a SQLite ledger**, not memory. Kill the process at any
moment (the pull-the-plug test), start it again, and it resumes: in-flight tasks go back to
pending, finished mutants are never re-run, and the interruption is written to the report.

## Run it (WSL2 or Linux, Docker, Node 22.18+, Python 3.12+)

```sh
cp .env.example .env            # add LLM_API_KEY (any OpenAI-compatible endpoint; default Meta Model API)
pip install -e ./engine
docker build -f engine/docker/Dockerfile.target -t falsegreen/target-py312:local engine/docker
git clone https://github.com/python-humanize/humanize ~/targets/humanize
echo '__version__ = "0.0.0"' > ~/targets/humanize/src/humanize/_version.py   # hatch-vcs file
tools/run-night.sh night-1       # start; run the same command again to resume
```

`FG_MIN_RUNTIME_HOURS=6` keeps the crew on duty after the work is done: it polls the target's
upstream and logs idle checks as `idle`, never as work. Output: `runs/<id>/run.log` (timestamped),
`ledger.db`, `patches/*.patch` (test-only), `morning-report.md`.

## Checks

`node --test` for the crew (`npm --prefix omega test`), `python -m pytest engine/tests fixtures`
for the engine. The Omega crew and engine are covered by the CI and Sonar workflows.

## Honest notes

- **Run length:** night-1 was active for about 1.85 h in two sessions (6.11 h from first to last event,
  4.26 h of that stopped). It is not a continuous 6-hour run. Details: [docs/PROGRESS.md](docs/PROGRESS.md).
- Mutation target: `python-humanize/humanize` at `064703f` (open source, not employer code).
- Tools used: Tirion (test-writing worker and repo work), Omega (agents), SonarQube Cloud,
  and **Claude Code**, which wrote a large part of the sweep, validator and crew code.
- A first-run Sonar scan of the *patched target* needs its own Sonar project; without one the
  gate for patches is reported as `unscanned`, never as passed.
- Sanitized run logs, reports and accepted test patches are published on the
  [`run-evidence` branch](https://github.com/HariSupikssa/FalseGreen/tree/run-evidence). No secrets are committed.
- Model spend is not recorded by the night crew; the report says `not tracked`.

## License

MIT, see [LICENSE](LICENSE).
