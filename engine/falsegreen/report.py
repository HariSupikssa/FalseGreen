"""Morning report: pure function of the ledger. Every number traces to rows."""

import json
import sqlite3


def render_markdown(conn: sqlite3.Connection, run_id: str) -> str:
    found = conn.execute('SELECT phase, config_json FROM runs WHERE id=?', (run_id,)).fetchone()
    if not found:
        raise ValueError(f'unknown run id: {run_id}')

    def count(sql: str) -> int:
        return conn.execute(sql, (run_id,)).fetchone()[0]

    def count_status(status: str) -> int:
        return conn.execute(
            "SELECT COUNT(*) FROM mutations WHERE run_id=? AND status=?",
            (run_id, status),
        ).fetchone()[0]

    lines = [f"# FalseGreen morning report — run {run_id}", ""]
    if found[0] == "SIMULATION":
        config = json.loads(found[1])
        lines.append("**OFFLINE SIMULATION** (simulation: true)")
        if "selected" not in config:
            lines.append("Legacy simulation. Discard synthetic counts and rerun the preview.")
        else:
            lines.extend([
                "No tests ran. The unverified preview uses an offline author double.",
                "No mutation score or qualifying run evidence is available.", "",
                f"- Unexecuted mutation sites: {count_status('UNEXECUTED')}",
                f"- R1 preview at INR 1000 for discount_eligible, site {config['selected']}",
                f"- Evidence from R1 — {config['quote']}",
                f"- R5 cancelled orders — {config['r5']['verdict']}",
                "- Review preview.patch before isolated validation. Sonar status is unscanned.",
            ])
        return "\n".join(lines) + "\n"
    if found[0] == "B":
        config = json.loads(found[1])
        state = conn.execute('SELECT status FROM runs WHERE id=?', (run_id,)).fetchone()[0]
        lines.extend([f"- Target: {config['target']} @ {config['pin']}", f"- Status: {state}",
                      f"- Image: {config['image']}", "- Sonar: unscanned", ""])
        for (body,) in conn.execute('SELECT body FROM results ORDER BY rowid'):
            row = json.loads(body)
            lines.append(f"- {row['ended']} `{row['task']}` attempt {row['attempt']}: "
                         f"{row['outcome']} ({row.get('passed', 0)} passed; "
                         f"{row.get('skipped', 0)} skipped; {row.get('collected', 0)} collected)")
        lines.extend(["", "See executions.jsonl and survivors.json. Survivors require review.", ""])
    lines.append(f"- Mutations: {count('SELECT COUNT(*) FROM mutations WHERE run_id=?')}")
    lines.append(f"- Killed: {count_status('KILLED')}")
    lines.append(f"- Survived: {count_status('SURVIVED')}")
    if found[0] == "B":
        lines.append(f"- Awaiting evidence review: {count_status('SURVIVED')}")
    else:
        lines.append(f"- Needs human: {count_status('NEEDS_HUMAN')}")
    for label, status in (("Killed by a new test", "KILLED_BY_TEST"), ("Awaiting a test", "NEEDS_TEST"),
                          ("Equivalent (no test possible)", "EQUIVALENT"), ("Inconclusive", "INCONCLUSIVE")):
        lines.append(f"- {label}: {count_status(status)}")
    for status in ("ACCEPTED", "REJECTED"):
        n = conn.execute("SELECT COUNT(*) FROM candidates c JOIN mutations m ON m.id=c.mutation_id "
                         "WHERE m.run_id=? AND c.status=?", (run_id, status)).fetchone()[0]
        lines.append(f"- Candidate tests {status.lower()}: {n}")
    lines.append(f"- Interruptions: {count('SELECT COUNT(*) FROM interruptions WHERE run_id=?')}")
    for detected, detail in conn.execute("SELECT detected_at, detail FROM interruptions WHERE run_id=? "
                                         "ORDER BY detected_at", (run_id,)).fetchall():
        lines.append(f"  - {detected}: {detail}")
    gate = conn.execute("SELECT gate_status FROM sonar_scans ORDER BY submitted_at DESC LIMIT 1").fetchone()
    lines.append(f"- SonarQube gate on the patched target: {gate[0] if gate else 'unscanned'}")
    spent = conn.execute(
        "SELECT SUM(charged_micros) FROM model_requests WHERE run_id=?",
        (run_id,)).fetchone()[0]
    lines.append(f"- Model spend charged (micros): {'not tracked' if spent is None else spent}")
    lines.append("")
    if found[0] == "B":
        lines.append("Next human action: inspect the survivor evidence. Phase B does not generate a patch.")
    else:
        lines.append("Next human action: review NEEDS_HUMAN rows and the test-only patch.")
    return "\n".join(lines) + "\n"


def render_html(conn: sqlite3.Connection, run_id: str) -> str:
    """Self-contained escaped HTML from the same ledger rows (no server)."""
    import html as _html
    md = render_markdown(conn, run_id)
    return ("<!doctype html><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>FalseGreen run {_html.escape(run_id)}</title>"
            "<style>body{font-family:system-ui;max-width:44em;margin:1em auto;padding:0 1em}"
            "pre{white-space:pre-wrap}</style>"
            f"<pre>{_html.escape(md)}</pre>")
