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
    blocked("baseline", "baseline is not yet wired to the Docker runner")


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
    blocked("run-mutant", "mutant execution is not yet wired to the Docker runner")


@app.command()
def validate(candidate: str) -> None:
    if not os.path.isfile(candidate):
        blocked("validate", f"candidate not found: {candidate}")
    blocked("validate", "validation is not yet wired to the Docker runner")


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
    blocked("run", "full M1 run is not yet wired; use demo-run for the executed slice")


@app.command()
def resume(run_id: str, root: str = ".") -> None:
    cp = os.path.join(root, "runs", run_id, "checkpoint.json")
    if not os.path.isfile(cp):
        blocked("resume", f"unknown run id: {run_id} (no checkpoint at {cp})")
    with open(cp, encoding="utf-8") as fh:
        state = json.load(fh)
    typer.echo(envelope("resume", {"status": "ok", "checkpoint": state}))


def _run_dir(root: str, run_id: str) -> str:
    return os.path.join(root, "runs", run_id)


def repo_pin(repo: str) -> str:
    """Pinned commit of the target (git HEAD), else a digest of its python sources."""
    import subprocess
    done = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True)
    if done.returncode == 0 and done.stdout.strip():
        return done.stdout.strip()
    from .docker_runner import tree_digest
    return tree_digest(repo)


@app.command("sweep")
def sweep_cmd(repo: str, source: str, run_id: str, root: str = ".", limit: int = 0,
              max_seconds: float = 0) -> None:
    """Run or resume the mutation sweep of one target source file (Docker)."""
    from . import sweep as sweep_mod
    if not os.path.isfile(os.path.join(repo, *source.split("/"))):
        blocked("sweep", f"source not found: {source}")
    result = sweep_mod.sweep(repo, source, _run_dir(root, run_id), run_id, repo_pin(repo),
                             limit or None, max_seconds or None)
    typer.echo(envelope("sweep", {**result, "status": "ok", "sweep_status": result["status"]}))


def _open(root: str, run_id: str, command: str):
    from . import ledger as ledger_mod
    db = os.path.join(_run_dir(root, run_id), "ledger.db")
    if not os.path.isfile(db):
        blocked(command, f"unknown run id: {run_id} (no ledger at {db})")
    return ledger_mod.connect(db)


@app.command("survivors")
def survivors_cmd(repo: str, run_id: str, root: str = ".", status: str = "SURVIVED") -> None:
    """Mutants in a status (default SURVIVED = awaiting triage) with agent context."""
    from . import sweep as sweep_mod
    conn = _open(root, run_id, "survivors")
    items = sweep_mod.survivors(conn, run_id, repo, status)
    typer.echo(envelope("survivors", {"status": "ok", "count": len(items), "items": items}))


@app.command("verdict")
def verdict_cmd(run_id: str, key: str, verdict: str, rationale: str, root: str = ".") -> None:
    from . import candidate
    conn = _open(root, run_id, "verdict")
    try:
        new_status = candidate.record_verdict(conn, run_id, key, verdict, rationale)
    except ValueError as exc:
        blocked("verdict", str(exc))
    typer.echo(envelope("verdict", {"status": "ok", "mutation_status": new_status}))


@app.command("check-candidate")
def check_candidate_cmd(repo: str, run_id: str, key: str, test_file: str,
                        root: str = ".", allow_import: list[str] = typer.Option([])) -> None:
    """Differential validation of an authored test (Docker). Test-only patch on success."""
    from . import candidate
    if not os.path.isfile(test_file):
        blocked("check-candidate", f"test file not found: {test_file}")
    conn = _open(root, run_id, "check-candidate")
    with open(test_file, encoding="utf-8") as fh:
        text = fh.read()
    try:
        result = candidate.validate_candidate(conn, _run_dir(root, run_id), run_id, key, text, repo,
                                              set(allow_import) | {"pytest", "math"})
    except ValueError as exc:
        blocked("check-candidate", str(exc))
    typer.echo(envelope("check-candidate", {"status": "ok", **result}))


@app.command("record-gate")
def record_gate_cmd(run_id: str, gate: str, root: str = ".") -> None:
    """Persist the SonarQube gate verdict for the patched target (passed|failed|unscanned)."""
    if gate not in ("passed", "failed", "unscanned"):
        blocked("record-gate", f"unknown gate state: {gate}")
    conn = _open(root, run_id, "record-gate")
    from .sweep import now
    conn.execute("INSERT OR IGNORE INTO repositories VALUES ('target','target','-','local',1,'-')")
    conn.execute("INSERT INTO sonar_scans(id, repo_id, commit_sha, patch_sha, scan_request_id, project_key, "
                 "submitted_at, completed_at, gate_status) VALUES (?,?,?,?,?,?,?,?,?)",
                 (f"scan-{run_id}-{now()}", "target", "-", "-", "-", "target", now(), now(), gate))
    conn.commit()
    typer.echo(envelope("record-gate", {"status": "ok", "gate": gate}))


def spec_sha_of_file(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


if __name__ == "__main__":
    app()
