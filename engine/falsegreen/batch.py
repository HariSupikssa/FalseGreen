"""JSON-only Omega tools for a fixed, pinned mutation workload. Never import targets."""
import ast
import difflib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import batch_docker as runtime, docker_runner, ledger, mutate, report
from .batch_docker import Blocked

HUMANIZE = "064703fce8ba943a3d026d69e9720f1e963b5195"
SETUP = ["collect", "baseline-1", "baseline-2"]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def write(path, text):
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    with tmp.open("xb") as stream:
        stream.write(text.encode())
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def inputs(target):
    if target == "humanize":
        root = Path("targets/humanize-py")
        def git(*args):
            return subprocess.check_output(["git", "-C", str(root), *args], timeout=20).decode().strip()
        if git("rev-parse", "HEAD") != HUMANIZE or git("status", "--porcelain"):
            raise Blocked("Humanize requires a clean pinned checkout")
        names = git("ls-files", "src", "tests", "pyproject.toml").splitlines()
        names = [p for p in names if p.endswith((".py", ".po", ".mo", ".toml"))]
        module = "src/humanize/number.py"
    elif target == "sample":
        root = Path("fixtures/sample_shop")
        names = ["shop.py", "spec.md", "tests/conftest.py", "tests/test_shop.py"]
        module = "shop.py"
    else:
        raise Blocked("Unsupported target")
    files = {}
    for name in names:
        path = root / name
        if path.resolve() != path.absolute() or not path.is_file() or path.stat().st_nlink != 1:
            raise Blocked("Unsafe input file")
        files[name] = path.read_bytes()
    if target == "humanize":
        # Generated version metadata is absent in the upstream source checkout.
        files["src/humanize/_version.py"] = b'__version__ = "0.0.0+064703f"\n'
    return files, module


def materialize(files, directory):
    directory.mkdir(mode=0o700)
    for name, data in files.items():
        dest = directory / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(data)


def plan(target, files, module):
    sha = docker_runner.source_digest(files.items())
    pin = HUMANIZE if target == "humanize" else hashlib.sha256(files["spec.md"]).hexdigest()
    source = files[module].decode().replace("\r\n", "\n")
    label = module if target == "humanize" else "fixtures/sample_shop/shop.py"
    sites = mutate.generate(source, label, pin)
    if target == "humanize":
        sites = sites[:5]
    if not sites:
        raise Blocked("No mutation sites")
    return {"target": target, "pin": pin, "sourceSha": sha, "module": module,
            "image": runtime.image(target), "sites": {s["key"]: s for s in sites},
            "jobs": SETUP + [s["key"] for s in sites]}


def mutation(source, site):
    # Git's Windows checkout may use CRLF. Match discovery's text view while
    # keeping the original byte digest for the input-change guard.
    source = source.replace("\r\n", "\n")
    altered = mutate.apply_one(source, site)
    original = ast.unparse(ast.parse(source))
    diff = "\n".join(difflib.unified_diff(original.splitlines(), altered.splitlines(),
                                         "original", "mutant", n=2, lineterm=""))
    return altered, diff


def initialize(db, run, target):
    files, module = inputs(target)
    config = plan(target, files, module)
    with db:
        db.execute("INSERT INTO runs VALUES (?,?,?,'B','RUNNING',?,NULL,0,?)",
                   (run, target, config["pin"], now(), encode(config)))
        db.execute("CREATE TABLE results(task TEXT PRIMARY KEY REFERENCES tasks(id), body TEXT NOT NULL)")
        for key in config["jobs"]:
            kind = "MUTANT" if key not in SETUP else key
            db.execute("INSERT INTO tasks(id,run_id,type,subject_key,status) VALUES(?,?,?,?,'PENDING')",
                       (key, run, kind, key))
            if kind == "MUTANT":
                site = config["sites"][key]
                db.execute("INSERT INTO mutations VALUES(?,?,?,?,?,?,'PENDING')",
                           (key, run, key, module, site["operator"], site["replacement"]))
    return config


def verify_inputs(config):
    files, _ = inputs(config["target"])
    if docker_runner.source_digest(files.items()) != config["sourceSha"]:
        raise Blocked("Target changed after discovery")
    return files


def checked(db):
    answer = {}
    for row in db.execute("SELECT t.id,t.status,t.completed_result_sha,s.outcome,r.body FROM tasks t "
                          "LEFT JOIN step_receipts s ON t.id=s.task_id LEFT JOIN results r ON t.id=r.task"):
        key, status, sha, outcome, body = row
        if status == "COMPLETED":
            if not body or digest(body) != sha or json.loads(body)["outcome"] != outcome or key in answer:
                raise Blocked("Missing or inconsistent completion receipt")
            answer[key] = json.loads(body)
        elif body or outcome:
            raise Blocked("Unexpected partial task receipt")
    for key, row in answer.items():
        if row["container"]:
            receipt = db.execute("SELECT e.container_id,e.stdout_sha,a.attempt_no FROM executions e "
                                 "JOIN task_attempts a ON a.id=e.task_attempt_id WHERE a.task_id=?", (key,)).fetchall()
            if receipt != [(row["container"], row.get("stdoutSha", digest("")), row["attempt"])]:
                raise Blocked("Execution receipt mismatch")
    return answer


def job_info(run, key, number, owner):
    if not re.fullmatch("[a-f0-9]{32}", owner):
        raise Blocked("Invalid task identity")
    return {"run": run, "task": key, "attempt": number, "owner": owner,
            "name": f"fg-{owner}", "collect": key == "collect"}


def current(db, run, key):
    row = db.execute("SELECT attempt_no,id FROM task_attempts WHERE task_id=? AND status='RUNNING'",
                     (key,)).fetchone()
    return job_info(run, key, *row) if row else None


def claim(db, run, key):
    owner = uuid.uuid4().hex
    number = db.execute("SELECT COUNT(*)+1 FROM task_attempts WHERE task_id=?", (key,)).fetchone()[0]
    ts = now()
    with db:
        updated = db.execute("UPDATE tasks SET status='RUNNING',lease_owner=?,lease_pid=?,heartbeat_at=? "
                             "WHERE id=? AND status='PENDING'", (owner, os.getpid(), ts, key))
        if updated.rowcount != 1:
            raise Blocked("Task unavailable")
        db.execute("INSERT INTO task_attempts VALUES(?,?,?,'docker','RUNNING',?,NULL,NULL,NULL)",
                   (owner, key, number, ts))
    return job_info(run, key, number, owner)


def normalize(key, result, done):
    if result["outcome"] not in ("FAILED", "PASSED"):
        return
    if result["suiteSha"] != done["collect"]["suiteSha"]:
        result["outcome"] = "COLLECTION"
    elif key != "baseline-1" and result["skipSha"] != done["baseline-1"]["skipSha"]:
        result["outcome"] = "INCONCLUSIVE"
    elif key not in SETUP:
        result["outcome"] = "SURVIVED" if result["outcome"] == "PASSED" else "KILLED"


def complete(db, job, result, cid=None):
    key, owner, ts = job["task"], job["owner"], now()
    start = db.execute("SELECT started_at FROM task_attempts WHERE id=?", (owner,)).fetchone()[0]
    duration = int((datetime.fromisoformat(ts) - datetime.fromisoformat(start)).total_seconds() * 1000)
    result.update(task=key, attempt=job["attempt"], started=start, ended=ts, container=cid, elapsedMs=duration)
    sha = digest(encode(result))
    outcome = result["outcome"]
    step = job["run"] + "|" + key
    with db:
        db.execute("INSERT INTO results VALUES(?,?)", (key, encode(result)))
        db.execute("UPDATE task_attempts SET status=?,ended_at=?,exit_code=?,artifact_sha=? WHERE id=?",
                   (outcome, ts, result["exit"], sha, owner))
        if key not in SETUP:
            db.execute("UPDATE mutations SET status=? WHERE id=?", (outcome, key))
        if cid:
            db.execute("INSERT INTO executions VALUES(?,?,NULL,?,?,0,'full',?,'none',?,?,?,?,?)",
                       (owner, owner, None if key in SETUP else key, key if key in SETUP else "MUTANT",
                        step, result["exit"], duration, result.get("stdoutSha", digest("")), cid, ts))
        # complete_task commits the result, unique step receipt and hash-chain event together.
        ledger.complete_task(db, key, owner, step, "SETUP" if key in SETUP else "MUTANT", outcome, sha, ts)
    return result


def cleanup(directory, job, cid):
    if cid:
        runtime.docker("rm", cid, missing=True)
    path = directory / job["name"]
    if path.is_dir() and path.resolve() == path.absolute():
        shutil.rmtree(path)


def interrupted(db, directory, job):
    ts = now()
    with db:
        db.execute("UPDATE task_attempts SET status='INTERRUPTED',ended_at=? WHERE id=?", (ts, job["owner"]))
        db.execute("UPDATE tasks SET status='PENDING' WHERE id=?", (job["task"],))
    cleanup(directory, job, None)


def guard_setup(key, done, jobs):
    for previous in jobs[:jobs.index(key)]:
        if previous not in done:
            raise Blocked("Out-of-order task")
        if previous in SETUP and done[previous]["outcome"] != ("COLLECTED" if previous == "collect" else "PASSED"):
            raise Blocked("Collection or baseline failed; no mutants authorized")


def execute(db, directory, config, key, action):
    run = directory.name
    done = checked(db)
    guard_setup(key, done, config["jobs"])
    if key in done:
        return {**done[key], "reused": True}
    job = current(db, run, key)
    if job:
        container = runtime.inspect(job)
        if container:
            if action == "launch":
                return {**container, "reconciled": True, "attempt": job["attempt"]}
            result = runtime.finish({**container, "collect": job["collect"]})
            normalize(key, result, done)
            complete(db, job, result, container["id"])
            cleanup(directory, job, container["id"])
            return result
        interrupted(db, directory, job)
    if action != "launch":
        raise Blocked("Container disappeared; resume to retry the unfinished task")
    files = verify_inputs(config)
    job = claim(db, run, key)
    if key not in SETUP:
        module = config["module"]
        try:
            altered, _ = mutation(files[module].decode(), config["sites"][key])
        except (ValueError, SyntaxError, OverflowError):
            return complete(db, job, {"outcome": "INVALID", "exit": -1})
        files[module] = altered.encode()
    workspace = directory / job["name"]
    materialize(files, workspace)
    runtime.launch(config, job, workspace)
    container = runtime.inspect(job)
    if not container:
        raise Blocked("Docker did not retain a container")
    return {**container, "attempt": job["attempt"], "reconciled": False}


def survivors(config, done):
    source = verify_inputs(config)[config["module"]].decode()
    records = []
    for key in config["jobs"][3:]:
        if done.get(key, {}).get("outcome") == "SURVIVED":
            site = config["sites"][key]
            _, diff = mutation(source, site)
            records.append({"mutation": site, "target": config["target"], "pin": config["pin"],
                            "sourceSha": config["sourceSha"], "module": config["module"], "diff": diff,
                            "execution": done[key], "baselines": [done[k] for k in SETUP[1:]],
                            "decision": "needs_human", "sonar": "unscanned"})
    return records


def summary(db, config):
    done = checked(db)
    run, status = db.execute("SELECT id,status FROM runs").fetchone()
    counts = dict(db.execute("SELECT status,COUNT(*) FROM mutations GROUP BY status"))
    return {"run": run, "target": config["target"], "pin": config["pin"], "status": status,
            "jobs": config["jobs"], "completed": [key for key in config["jobs"] if key in done],
            "setup": [done[key] for key in SETUP if key in done], "counts": counts,
            "attempts": db.execute("SELECT COUNT(*) FROM task_attempts").fetchone()[0],
            "interruptions": db.execute("SELECT COUNT(*) FROM interruptions").fetchone()[0]}


def export(db, directory, config):
    info = summary(db, config)
    done = checked(db)
    records = survivors(config, done)
    entries = []
    for key, num, owner, start, end, status in db.execute(
            "SELECT task_id,attempt_no,id,started_at,ended_at,status FROM task_attempts ORDER BY rowid"):
        row = done.get(key, {})
        entries.append({"run": directory.name, "task": key, "attempt": num, "attemptId": owner,
                        "started": start, "ended": end, "outcome": status,
                        **(row if row.get("attempt") == num else {})})
    write(directory / "executions.jsonl", "".join(encode(item) + "\n" for item in entries))
    write(directory / "survivors.json", json.dumps(records, indent=2))
    write(directory / "report.md", report.render_markdown(db, directory.name))
    write(directory / "report.html", report.render_html(db, directory.name))
    write(directory / "status.json", json.dumps(info, indent=2))
    return info


def recover(db, directory, config):
    verify_inputs(config)
    if runtime.image(config["target"]) != config["image"]:
        raise Blocked("Docker image changed")
    info = summary(db, config)
    if info["status"] != "RUNNING":
        raise Blocked("Batch already completed")
    for key, row in checked(db).items():
        if row["container"]:
            owner = db.execute("SELECT lease_owner FROM tasks WHERE id=?", (key,)).fetchone()[0]
            job = job_info(directory.name, key, row["attempt"], owner)
            if (directory / job["name"]).exists():
                container = runtime.inspect(job)
                if container and container["id"] != row["container"]:
                    raise Blocked("Unexpected container identity")
                cleanup(directory, job, row["container"] if container else None)
    with db:
        db.execute("INSERT INTO interruptions VALUES(?,?,?,'B',?,?)",
                   (uuid.uuid4().hex, directory.name, now(), encode(info["completed"]), now()))
    return info


def dispatch(db, directory, request):
    action = request["action"]
    if action == "init":
        initialize(db, directory.name, request["target"])
    config = json.loads(db.execute("SELECT config_json FROM runs WHERE id=?", (directory.name,)).fetchone()[0])
    if action == "resume":
        return recover(db, directory, config)
    if action in ("launch", "finish"):
        return execute(db, directory, config, request["task"], action)
    if action == "handoff":
        return survivors(config, checked(db))
    if action == "complete":
        if set(checked(db)) != set(config["jobs"]):
            raise Blocked("Incomplete ledger")
        with db:
            db.execute("UPDATE runs SET status='COMPLETED',ended_at=? WHERE status='RUNNING'", (now(),))
    if action in ("report", "complete"):
        return export(db, directory, config)
    if action in ("init", "status"):
        return summary(db, config)
    if action.startswith("review-"):
        from .review import review
        return review(db, directory, config, request)
    raise Blocked("Unknown engine operation")


def main():
    try:
        request = json.load(sys.stdin)
        run = request["run"]
        directory = Path("runs", run).absolute()
        if not re.fullmatch(r"b-[a-z0-9-]{1,40}", run) or directory.resolve() != directory:
            raise Blocked("Unsafe batch ID or directory")
        for file in directory.iterdir():
            if file.resolve() != file or (file.is_file() and file.stat().st_nlink != 1):
                raise Blocked("Unsafe run artifact")
        path = directory / "ledger.db"
        init = request["action"] == "init"
        if path.exists() == init:
            raise Blocked("Missing or existing ledger")
        # A Python child may briefly outlive its Node parent. Serialize takeover
        # with that exact child, never with an age or PID heuristic.
        with closing(sqlite3.connect(directory / "engine.sqlite", timeout=210)) as gate:
            if request["action"] != "status":
                gate.execute("BEGIN IMMEDIATE")
            with closing((ledger.init_db if init else ledger.connect)(str(path))) as db:
                body = dispatch(db, directory, request)
        print(encode({"ok": True, "body": body}))
        return 0
    except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, sqlite3.Error,
            subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, Blocked) else type(exc).__name__
        print(encode({"ok": False, "reason": reason}))
        return 1
