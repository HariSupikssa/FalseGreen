"""Render STATUS.md from a run.log: elapsed time and counts come straight from the log lines."""
import collections
import datetime
import json
import sys


def render(log_path: str, run_id: str) -> str:
    events, bad = [], 0
    with open(log_path, encoding="utf-8") as fh:
        for line in fh:
            try:
                events.append(json.loads(line))
            except ValueError:
                bad += 1
    if not events:
        return f"# Night Shift run `{run_id}`\n\nNo events yet.\n"
    ts = [datetime.datetime.fromisoformat(e["ts"].replace("Z", "+00:00")) for e in events]
    kinds = collections.Counter(e["event"] for e in events)
    last_mutants = next((e["mutants"] for e in reversed(events) if e["event"] == "mutant"), {})
    verdicts = collections.Counter(e.get("verdict") for e in events if e["event"] == "triage")
    cands = collections.Counter(e.get("status") for e in events if e["event"] == "candidate")
    hours = (max(ts) - min(ts)).total_seconds() / 3600
    ordered = sorted(ts)
    gaps = [(b - a).total_seconds() / 3600 for a, b in zip(ordered, ordered[1:])]
    stopped = sum(g for g in gaps if g > 0.5)  # the crew logs at least every ~15 min while alive
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    recent = "\n".join(f"- `{e['ts']}` {e['event']}" + (f" {e.get('key', '')} {e.get('status', e.get('verdict', ''))}" if e["event"] != "watch" else f" idle={e.get('idle')}")
                       for e in events[-12:])
    return f"""# Night Shift run `{run_id}` (live, auto-published)

- Started (UTC): `{min(ts).isoformat(timespec='seconds')}`
- Last event (UTC): `{max(ts).isoformat(timespec='seconds')}`
- **Active: {hours - stopped:.2f} h** ({hours:.2f} h first to last event, {stopped:.2f} h stopped) · published `{now}`
- Target: python-humanize/humanize @ `064703f`
- Mutants: {dict(last_mutants)}
- Triage verdicts: {dict(verdicts)}
- Tirion tests: {dict(cands)} · authoring attempts: {kinds.get('author', 0)}
- Restarts/resumes: {kinds.get('resume', 0)} · crew errors: {kinds.get('triage_error', 0) + kinds.get('author_error', 0)}
- Idle watch checks (no work, only polling upstream): {kinds.get('watch', 0)}
- Unparseable log lines: {bad}

Full log: [`runs/evidence/{run_id}/run.log`](runs/evidence/{run_id}/run.log)

## Latest events
{recent}
"""


if __name__ == "__main__":
    print(render(sys.argv[1], sys.argv[2]))
