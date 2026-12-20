"""Morning report: pure function of the ledger. Every number traces to rows."""

import sqlite3


def render_markdown(conn: sqlite3.Connection, run_id: str) -> str:
    found = conn.execute('SELECT 1 FROM runs WHERE id=?', (run_id,)).fetchone()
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
    lines.append(f"- Mutations: {count('SELECT COUNT(*) FROM mutations WHERE run_id=?')}")
    lines.append(f"- Killed: {count_status('KILLED')}")
    lines.append(f"- Survived: {count_status('SURVIVED')}")
    lines.append(f"- Needs human: {count_status('NEEDS_HUMAN')}")
    lines.append(f"- Interruptions: {count('SELECT COUNT(*) FROM interruptions WHERE run_id=?')}")
    spent = conn.execute(
        "SELECT COALESCE(SUM(charged_micros),0) FROM model_requests WHERE run_id=?",
        (run_id,)).fetchone()[0]
    lines.append(f"- Model spend charged (micros): {spent}")
    lines.append("")
    lines.append("Next human action: review NEEDS_HUMAN rows and the test-only patch.")
    return "\n".join(lines) + "\n"
