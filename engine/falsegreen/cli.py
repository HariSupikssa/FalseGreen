"""Versioned JSON CLI boundary (fg-cli/1) + user entry point.

Internal commands print one JSON object. A missing repo, unknown run or
disabled runner NEVER returns ok: it emits {"status": "blocked", ...}
and exits non-zero (3 = blocked, 2 = bad input).
"""
import hashlib
import json
import os

import typer

from . import CLI_VERSION
from . import mutate as mutate_mod

app = typer.Typer()


def envelope(command: str, payload: dict) -> str:
    return json.dumps({"cli_version": CLI_VERSION, "command": command, **payload})


def blocked(command: str, reason: str) -> None:
    typer.echo(envelope(command, {"status": "blocked", "reason": reason}))
    raise typer.Exit(code=3)


@app.command()
def inspect(repo: str) -> None:
    if not os.path.isdir(repo):
        blocked("inspect", f"repo not found: {repo}")
    typer.echo(envelope("inspect", {"repo": repo, "status": "ok"}))


@app.command()
def baseline(repo: str, repeats: int = 2) -> None:
    if not os.path.isdir(repo):
        blocked("baseline", f"repo not found: {repo}")
    blocked("baseline", "docker runner unavailable: daemon not started (M0.4)")


@app.command()
def mutate(spec: str, path: str) -> None:
    if not os.path.isfile(spec) or not os.path.isfile(path):
        blocked("mutate", "spec or source file not found")
    with open(spec, "rb") as fh:
        spec_sha = hashlib.sha256(fh.read()).hexdigest()
    with open(path, "r", encoding="utf-8") as fh:
        source = fh.read()
    sites = mutate_mod.generate(source, path, spec_sha)
    typer.echo(envelope("mutate", {"status": "ok", "sites": sites, "count": len(sites)}))


@app.command("run-mutant")
def run_mutant(mutation_key: str) -> None:
    blocked("run-mutant", "docker runner unavailable: daemon not started (M0.4)")


@app.command()
def validate(candidate: str) -> None:
    if not os.path.isfile(candidate):
        blocked("validate", f"candidate not found: {candidate}")
    blocked("validate", "docker runner unavailable: daemon not started (M0.4)")


@app.command()
def patch(run_id: str) -> None:
    blocked("patch", f"no verified patch for run {run_id} yet")


@app.command("demo-run")
def demo_run(root: str = ".") -> None:
    """Real Docker-executed M1 slice (offline author double, labelled)."""
    from .demo_run import run as _run
    result = _run(root)
    typer.echo(envelope("demo-run", {"status": "ok", **result}))


@app.command()
def simulate(root: str = ".") -> None:
    """LABELLED offline simulation (never a qualifying run)."""
    from .simulate import run_simulation
    try:
        result = run_simulation(root)
    except (ValueError, OSError, SyntaxError) as exc:
        blocked("simulate", str(exc))
    typer.echo(envelope("simulate", {"status": "ok", **result}))


@app.command()
def report(run_id: str, root: str = ".") -> None:
    import sqlite3
    from . import ledger as ledger_mod
    from .report import render_markdown
    db = os.path.join(root, "runs", run_id, "ledger.db")
    if not os.path.isfile(db):
        blocked("report", f"unknown run id: {run_id} (no ledger at {db})")
    conn = ledger_mod.connect(db)
    try:
        md = render_markdown(conn, run_id)
    except ValueError as exc:
        blocked("report", str(exc))
    finally:
        conn.close()
    typer.echo(envelope("report", {"status": "ok", "markdown": md}))


@app.command()
def run(repo: str) -> None:
    """User entry point: full M1 run (blocked until Docker + Python exist)."""
    if not os.path.isdir(repo):
        blocked("run", f"repo not found: {repo}")
    blocked("run", "prerequisites missing: Python 3.12 / Docker daemon (see README)")


@app.command()
def resume(run_id: str, root: str = ".") -> None:
    cp = os.path.join(root, "runs", run_id, "checkpoint.json")
    if not os.path.isfile(cp):
        blocked("resume", f"unknown run id: {run_id} (no checkpoint at {cp})")
    with open(cp, encoding="utf-8") as fh:
        state = json.load(fh)
    typer.echo(envelope("resume", {"status": "ok", "checkpoint": state}))


def spec_sha_of_file(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


if __name__ == "__main__":
    app()
