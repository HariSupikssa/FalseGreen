"""Resumable, Docker-isolated mutation sweep over a real target repo.

Every mutant is one ledger task. A kill -9 at any point leaves tasks CLAIMED;
the next start returns them to PENDING and finished work is never repeated
(task + step_receipt rows are written in one transaction by ledger.complete_task).
Docker is injected (`pytest_runner`) so the logic is unit-testable without it.
"""
import ast
import datetime
import difflib
import json
import os
import shutil
import subprocess
import time

from . import docker_runner, ledger, mutate

TARGET_IMAGE = "falsegreen/target-py312:local"
PYTEST_FLAGS = ["-x", "-p", "no:cacheprovider"]
TARGET_ENV = {"PYTHONPATH": "src", "PYTHONDONTWRITEBYTECODE": "1",
              **({"PYTEST_ADDOPTS": os.environ["FG_PYTEST_ADDOPTS"]} if os.environ.get("FG_PYTEST_ADDOPTS") else {})}
OWNER = "sweep-worker"


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def log(run_dir: str, event: str, **fields) -> None:
    """Append one timestamped JSON line to the run log (the 6-hour evidence)."""
    with open(os.path.join(run_dir, "run.log"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": now(), "event": event, **fields}) + "\n")


def docker_pytest(run_id: str, label: str, workdir: str, extra=(), timeout: int = 300,
                  image: str = TARGET_IMAGE) -> dict:
    argv = docker_runner.run_argv(run_id, label, 1, os.path.abspath(workdir),
                                  [*PYTEST_FLAGS, *(extra or ["tests"])], TARGET_ENV, image)
    result = docker_runner.execute(argv, timeout_s=timeout)
    if result["outcome"] == "timeout":  # client timeout leaves the container running
        ids = subprocess.run(["docker", "ps", "-q", "--filter", f"label=falsegreen.task={label}"],
                             capture_output=True, text=True).stdout.split()
        if ids:
            subprocess.run(["docker", "kill", *ids], capture_output=True)
    return result


def make_workdir(repo: str, dest: str, source_rel: str, new_source: str | None) -> str:
    shutil.rmtree(dest, ignore_errors=True)  # a killed run leaves its copy behind
    shutil.copytree(repo, dest, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".venv"))
    if new_source is not None:
        with open(os.path.join(dest, *source_rel.split("/")), "w", encoding="utf-8") as fh:
            fh.write(new_source)
    return dest


def classify(result: dict) -> str:
    """failed/collection-crash/timeout = the suite noticed the mutant."""
    outcome = result["outcome"]
    if outcome == "passed":
        return "SURVIVED"
    if outcome in ("failed", "inconclusive", "timeout"):
        return "KILLED"
    return "INCONCLUSIVE"  # infra / usage error: never counted as a kill


def site_context(source: str, site: dict) -> dict:
    line = int(site["span"].split(":")[0])
    best = None
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.lineno <= line <= node.end_lineno
                and (best is None or node.lineno >= best.lineno)):
            best = node
    mutated = mutate.apply_one(source, site)
    diff = "\n".join(difflib.unified_diff(
        ast.unparse(ast.parse(source)).splitlines(), mutated.splitlines(),
        "original", "mutant", n=2, lineterm=""))
    return {"function": best.name if best else "<module>", "line": line, "diff": diff,
            "function_source": (ast.get_source_segment(source, best) or "")[:4000] if best else ""}


def open_run(run_dir: str, run_id: str, repo_id: str, commit: str):
    os.makedirs(run_dir, exist_ok=True)
    conn = ledger.init_db(os.path.join(run_dir, "ledger.db"))
    conn.execute("INSERT OR IGNORE INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
                 (run_id, repo_id, commit, "EXECUTION", "RUNNING", now(), None, 0, "{}"))
    conn.commit()
    return conn


def reclaim_interrupted(conn, run_dir: str, run_id: str) -> int:
    """After a crash: CLAIMED/RUNNING tasks go back to PENDING; the event is recorded."""
    cur = conn.execute("UPDATE tasks SET status='PENDING', lease_owner=NULL "
                       "WHERE run_id=? AND status IN ('CLAIMED','RUNNING')", (run_id,))
    if cur.rowcount:
        conn.execute("INSERT INTO interruptions VALUES (?,?,?,?,?,?)",
                     (f"int-{time.time_ns()}", run_id, now(), "sweep",
                      f"reclaimed {cur.rowcount} in-flight task(s) after restart", now()))
    conn.commit()
    log(run_dir, "resume" if cur.rowcount else "start", reclaimed=cur.rowcount, **counts(conn, run_id))
    return cur.rowcount


def counts(conn, run_id: str) -> dict:
    rows = conn.execute("SELECT status, COUNT(*) FROM mutations WHERE run_id=? GROUP BY status",
                        (run_id,)).fetchall()
    return {"mutants": dict(rows)}


def register_sites(conn, run_id: str, source_rel: str, source: str, pin: str) -> int:
    sites = mutate.generate(source, source_rel, pin)
    for site in sites:
        key = site["key"]
        conn.execute("INSERT OR IGNORE INTO mutations VALUES (?,?,?,?,?,?,?)",
                     (key, run_id, key, source_rel, site["operator"],
                      json.dumps({**site, "path": source_rel}), "UNEXECUTED"))
        conn.execute("INSERT OR IGNORE INTO tasks(id, run_id, type, subject_key, status) "
                     "VALUES (?,?,?,?,?)", (f"mutant:{key}", run_id, "mutant", key, "PENDING"))
    conn.commit()
    return len(sites)


def sweep(repo: str, source_rel: str, run_dir: str, run_id: str, pin: str, limit: int | None = None,
          max_seconds: float | None = None, runner=docker_pytest) -> dict:
    """Run (or resume) the sweep. Returns counts. `runner` is injectable for tests."""
    conn = open_run(run_dir, run_id, os.path.basename(os.path.abspath(repo)), pin[:16])
    with open(os.path.join(repo, *source_rel.split("/")), encoding="utf-8") as fh:
        source = fh.read()
    reclaim_interrupted(conn, run_dir, run_id)
    total = register_sites(conn, run_id, source_rel, source, pin)
    work = os.path.join(run_dir, "work")
    os.makedirs(work, exist_ok=True)
    if not conn.execute("SELECT 1 FROM step_receipts WHERE step_key=?", (f"{run_id}|baseline",)).fetchone():
        base = runner(run_id, "baseline", make_workdir(repo, os.path.join(work, "baseline"), source_rel, None))
        shutil.rmtree(os.path.join(work, "baseline"), ignore_errors=True)
        if base["outcome"] != "passed":
            log(run_dir, "baseline_failed", outcome=base["outcome"], tail=base.get("stderr_tail", ""))
            return {"status": "baseline_failed", "baseline": base["outcome"]}
        conn.execute("INSERT OR IGNORE INTO tasks(id, run_id, type, subject_key, status) VALUES (?,?,?,?,?)",
                     (f"baseline:{run_id}", run_id, "baseline", "baseline", "PENDING"))
        conn.commit()
        ledger.claim_task(conn, run_id, "baseline", "baseline", OWNER, os.getpid(), "host", now())
        ledger.complete_task(conn, f"baseline:{run_id}", OWNER, f"{run_id}|baseline", "baseline", "passed", "-", now())
        log(run_dir, "baseline_passed", sites=total)
    started, done = time.monotonic(), 0
    while limit is None or done < limit:
        if max_seconds is not None and time.monotonic() - started > max_seconds:
            break
        row = conn.execute("SELECT subject_key FROM tasks WHERE run_id=? AND type='mutant' AND status='PENDING' "
                           "ORDER BY subject_key LIMIT 1", (run_id,)).fetchone()
        if row is None:
            break
        key = row[0]
        if not ledger.claim_task(conn, run_id, "mutant", key, OWNER, os.getpid(), "host", now()):
            continue
        site = json.loads(conn.execute("SELECT diff FROM mutations WHERE id=?", (key,)).fetchone()[0])
        t0 = time.monotonic()
        dest = make_workdir(repo, os.path.join(work, key), source_rel, mutate.apply_one(source, site))
        try:
            result = runner(run_id, f"m-{key}", dest)
        finally:
            shutil.rmtree(dest, ignore_errors=True)
        status = classify(result)
        conn.execute("UPDATE mutations SET status=? WHERE id=?", (status, key))
        ledger.complete_task(conn, f"mutant:{key}", OWNER, f"{run_id}|mutant|{key}", "mutant", status, "-", now())
        done += 1
        log(run_dir, "mutant", key=key, status=status, operator=site["operator"],
            replacement=site["replacement"], line=int(site["span"].split(":")[0]),
            secs=round(time.monotonic() - t0, 1), **counts(conn, run_id))
    remaining = conn.execute("SELECT COUNT(*) FROM tasks WHERE run_id=? AND type='mutant' AND status='PENDING'",
                             (run_id,)).fetchone()[0]
    if remaining == 0:
        conn.execute("UPDATE runs SET status='SWEEP_DONE' WHERE id=?", (run_id,))
        conn.commit()
    log(run_dir, "sweep_pause" if remaining else "sweep_done", remaining=remaining)
    return {"status": "done" if remaining == 0 else "partial", "ran": done, "remaining": remaining,
            **counts(conn, run_id)}


def survivors(conn, run_id: str, repo: str, status: str = "SURVIVED") -> list:
    """Mutants in `status` (default: awaiting triage) with the context an agent needs."""
    sources: dict = {}
    out = []
    for key, diff_json in conn.execute("SELECT id, diff FROM mutations WHERE run_id=? AND status=? "
                                       "ORDER BY id", (run_id, status)).fetchall():
        site = json.loads(diff_json)
        if site["path"] not in sources:
            with open(os.path.join(repo, *site["path"].split("/")), encoding="utf-8") as fh:
                sources[site["path"]] = fh.read()
        source = sources[site["path"]]
        out.append({"key": key, "operator": site["operator"], "replacement": site["replacement"],
                    "path": site["path"], **site_context(source, site),
                    "attempts": conn.execute("SELECT COUNT(*) FROM candidates WHERE mutation_id=?",
                                             (key,)).fetchone()[0]})
    return out
