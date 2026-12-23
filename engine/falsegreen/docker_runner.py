"""Docker runner: collection and execution are SEPARATE commands.

A successful --collect-only run proves nothing. Classification follows
pytest exit codes (0 pass, 1 failed, 2 interrupted, 3 internal, 4 usage,
5 no tests) and Docker launch failures are classified BEFORE any pytest
output is parsed. Infra/collection/interrupt outcomes never count as
kills. The launcher is injectable so unit tests use a fake, never a host.
"""
import hashlib
import os
import subprocess

IMAGE = "falsegreen/sample-py312:local"

PYTEST_OUTCOMES = {0: "passed", 1: "failed", 2: "inconclusive",
                   3: "infra", 4: "infra", 5: "collection"}


def source_digest(paths: list) -> str:
    """Framed digest over sorted (relative path, bytes) pairs."""
    h = hashlib.sha256()
    for rel, data in sorted(paths):
        h.update(f"{len(rel)}:{rel}".encode())
        h.update(f"{len(data)}:".encode())
        h.update(data)
    return h.hexdigest()


def tree_digest(root: str) -> str:
    pairs = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if name.endswith(".py"):
                full = os.path.join(dirpath, name)
                with open(full, "rb") as fh:
                    pairs.append((os.path.relpath(full, root).replace(os.sep, "/"), fh.read()))
    return source_digest(pairs)


def _base_argv(run_id: str, task_id: str, attempt: int, workdir: str,
               env: dict | None = None, image: str = IMAGE) -> list:
    argv = ["docker", "run", "--rm", "--network", "none"]
    for key, value in (env or {}).items():
        argv += ["-e", f"{key}={value}"]
    return argv + [
        "--cpus", "1", "--memory", "512m", "--read-only",
        "--tmpfs", "/tmp:size=64m",
        "--label", f"falsegreen.run={run_id}",
        "--label", f"falsegreen.task={task_id}",
        "--label", f"falsegreen.attempt={attempt}",
        "-v", f"{workdir}:/work:ro", "-w", "/work", image,
    ]


def collect_argv(run_id: str, task_id: str, attempt: int, workdir: str) -> list:
    return _base_argv(run_id, task_id, attempt, workdir) + [
        "python", "-m", "pytest", "-q", "--collect-only"]


def run_argv(run_id: str, task_id: str, attempt: int, workdir: str,
             test_ids: list, env: dict | None = None, image: str = IMAGE) -> list:
    return _base_argv(run_id, task_id, attempt, workdir, env, image) + [
        "python", "-m", "pytest", "-q"] + list(test_ids)


def cleanup_argv(run_id: str) -> list:
    return ["docker", "ps", "-aq", "--filter", f"label=falsegreen.run={run_id}"]


def _default_launcher(argv: list, timeout_s: int):
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout_s)
        return done.returncode, False, done.stdout, done.stderr
    except subprocess.TimeoutExpired as exc:
        return -1, True, exc.stdout or "", exc.stderr or ""
    except OSError as exc:
        return -2, False, "", str(exc)


def execute(argv: list, timeout_s: int = 120, launcher=None,
            expected_ids: list | None = None) -> dict:
    run = launcher or _default_launcher
    code, timed_out, stdout, stderr = run(argv, timeout_s)
    if timed_out:
        return {"outcome": "timeout", "exit_code": code}
    if code in (125, 126, 127) or code == -2:
        return {"outcome": "infra", "exit_code": code,
                "reason": "docker launch failure (classified before pytest parsing)"}
    outcome = PYTEST_OUTCOMES.get(code, "infra")
    result = {"outcome": outcome, "exit_code": code, "stderr_tail": stderr[-500:]}
    if outcome == "failed":
        result["assertion_failure"] = "assert" in (stdout + stderr)
    if expected_ids is not None and outcome in ("passed", "failed"):
        missing = [t for t in expected_ids if t not in stdout]
        if missing:
            result["outcome"] = "collection"
            result["reason"] = f"expected test ids not observed: {missing}"
    return result
