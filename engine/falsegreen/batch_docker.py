"""Detached variant of docker_runner: retain logs until the SQLite receipt commits."""
import hashlib
import json
import re
import subprocess

from . import docker_runner

IMAGES = {"sample": docker_runner.IMAGE, "humanize": "falsegreen/humanize-py312:local"}
TIMEOUT = 180


class Blocked(RuntimeError):
    """A safe message for the CLI, never include subprocess text."""


def docker(*args, timeout=30, missing=False):
    result = subprocess.run(["docker", *args], capture_output=True, encoding="utf8",
                            errors="replace", timeout=timeout, check=False)
    if result.returncode:
        if missing and "No such container" in result.stderr:
            return None
        raise Blocked(f"Docker {args[0]} failed; check local engine, mount and image access")
    return result.stdout.strip()


def image(target):
    digest = docker("image", "inspect", "--format", "{{.Id}}", IMAGES[target])
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise Blocked("Missing local image digest")
    return digest


# Runs only inside the disposable container. Capture pytest reports rather than
# guessing from exit 1, test output, a traceback string or a coloured summary.
PROBE = '''import json, sys, pytest
class Probe:
    def __init__(self):
        self.rows = dict(ids=[], passed=[], skipped=[], failed=[], errors=0, collection=0)
    def pytest_collection_finish(self, session):
        self.rows["ids"] = [i.nodeid for i in session.items]
    def pytest_collectreport(self, report):
        if report.failed:
            self.rows["collection"] += 1
    def pytest_runtest_logreport(self, report):
        if report.skipped:
            self.rows["skipped"].append(report.nodeid)
        elif report.when == "call" and report.passed:
            self.rows["passed"].append(report.nodeid)
        elif report.failed:
            if report.when != "call":
                self.rows["errors"] += 1
                return
            crash = getattr(report.longrepr, "reprcrash", None)
            self.rows["failed"].append([report.nodeid, getattr(crash, "lineno", 0),
                getattr(crash, "message", "").startswith(("assert ", "AssertionError")),
                str(getattr(crash, "path", "")).removeprefix("/work/")])
p = Probe()
code = pytest.main(sys.argv[1:], plugins=[p])
print("\\nFG_PYTEST " + json.dumps(p.rows, separators=(",", ":")), flush=True)
sys.exit(code)
'''


def launch(config, job, path, tests=()):
    run, task, number = job["run"], job["task"], job["attempt"]
    argv = docker_runner.run_argv(run, task, number, str(path), list(tests),
                                  {"PYTHONPATH": "/work/src", "PYTHONDONTWRITEBYTECODE": "1"})
    index = argv.index(docker_runner.IMAGE)
    # The in-container deadline also applies when the host disappears mid-job.
    argv[index:index + 4] = [config["image"], "timeout", "-k", "3", str(TIMEOUT - 5),
                            "python", "-c", PROBE, "-p", "no:cacheprovider"]
    if job["collect"]:
        argv.append("--collect-only")
    argv[2:3] = ["--detach", "--name", job["name"], "--pull", "never", "--pids-limit", "96",
                 "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    return docker(*argv[1:], timeout=60)


def inspect(job):
    raw = docker("container", "inspect", "--format",
                 '{{.Id}} {{.State.Status}} {{.State.ExitCode}} {{json .Config.Labels}}',
                 job["name"], missing=True)
    if raw is None:
        return None
    cid, status, code, encoded = raw.split(" ", 3)
    labels = json.loads(encoded)
    if not re.fullmatch("[a-f0-9]{64}", cid) or any(
            labels.get(f"falsegreen.{k}") != str(job[k]) for k in ("run", "task", "attempt")):
        raise Blocked("Refusing unrelated container")
    return {"id": cid, "state": status, "code": int(code)}


def classify(code, output, collect=False):
    base = docker_runner.execute([], launcher=lambda *_: (code, False, output, ""))
    result = {"exit": code, "stdoutSha": hashlib.sha256(output.encode()).hexdigest(),
              "outcome": "TIMEOUT" if code == 124 else "INFRA"}
    lines = [s[10:] for s in output.splitlines() if s.startswith("FG_PYTEST ")]
    if len(lines) != 1 or base["outcome"] == "infra":
        return result
    try:
        data = json.loads(lines[0])
    except ValueError:
        return result
    if not isinstance(data, dict) or not all(isinstance(data.get(k), list) for k in ("ids", "passed", "skipped", "failed")):
        return result
    ids = data["ids"]
    passed, skipped, failed = data["passed"], data["skipped"], data["failed"]
    result.update(collected=len(ids), passed=len(passed), skipped=len(skipped), failed=failed,
                  suiteSha=hashlib.sha256(json.dumps(ids).encode()).hexdigest(),
                  skipSha=hashlib.sha256(json.dumps(skipped).encode()).hexdigest())
    if data["collection"] or not ids or code == 5:
        result["outcome"] = "COLLECTION"
    elif data["errors"] or code == 2:
        result["outcome"] = "INCONCLUSIVE"
    elif collect:
        result["outcome"] = "COLLECTED" if code == 0 else "COLLECTION"
    elif sorted(ids) != sorted(passed + skipped + [f[0] for f in failed]):
        result["outcome"] = "INCONCLUSIVE"
    elif code == 0 and passed and not failed:
        result["outcome"] = "PASSED"
    elif code == 1 and failed:
        result["outcome"] = "FAILED"
    return result


def finish(container):
    cid = container["id"]
    if container["state"] == "created":
        docker("start", cid)
    try:
        code = int(docker("wait", cid, timeout=TIMEOUT))
    except subprocess.TimeoutExpired:
        docker("kill", cid)
        return {"outcome": "TIMEOUT", "exit": -1}
    return classify(code, docker("logs", cid), container["collect"])
