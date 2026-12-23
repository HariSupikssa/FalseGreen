"""Offline state-machine tests. Container calls below are doubles, not execution proof."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from falsegreen import batch, batch_docker as docker, ledger

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def batch_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    shutil.copytree(ROOT / "fixtures/sample_shop", tmp_path / "fixtures/sample_shop")
    folder = tmp_path / "runs/b-test"
    folder.mkdir(parents=True)
    monkeypatch.setattr(docker, "image", lambda target: "test-image")
    db = ledger.init_db(str(folder / "ledger.db"))
    batch.dispatch(db, folder, {"action": "init", "target": "sample"})
    containers = {}
    def launch(config, job, path, tests=()):
        assert path.is_dir()
        containers[job["name"]] = {"id": job["owner"], "state": "running"}
    monkeypatch.setattr(docker, "launch", launch)
    monkeypatch.setattr(docker, "inspect", lambda job: containers.get(job["name"]))
    monkeypatch.setattr(docker, "docker", lambda *a, **kw: None)
    monkeypatch.setattr(docker, "finish", lambda c: {"outcome": "COLLECTED" if c["collect"] else "PASSED",
                        "exit": 0, "collected": 8, "passed": 8, "suiteSha": "fixture", "skipSha": "none"})
    yield db, folder, containers
    db.close()


def test_offline_batch_recovers_retained_and_missing_container(batch_run):
    db, folder, containers = batch_run
    def call(action, task=None):
        return batch.dispatch(db, folder, {"action": action, "task": task})
    jobs = call("status")["jobs"]
    assert len(jobs) == 18
    with pytest.raises(docker.Blocked, match="order"):
        call("launch", jobs[-1])
    for i, job in enumerate(jobs):
        launch = call("launch", job)
        if i == 5:
            assert call("resume")["completed"] == jobs[:i]
            assert call("launch", job)["id"] == launch["id"]
        if i == 6:
            containers.clear()
            assert call("launch", job)["attempt"] == 2
        call("finish", job)
        assert call("launch", job)["reused"] is True
    assert len(call("handoff")) == 15
    info = call("complete")
    assert info["attempts"] == 19 and info["interruptions"] == 1
    assert "INTERRUPTED" in (folder / "executions.jsonl").read_text()
    assert call("report") == info
    with pytest.raises(docker.Blocked, match="already completed"):
        call("resume")
    db.execute("DELETE FROM executions WHERE phase='collect'")
    with pytest.raises(docker.Blocked, match="receipt"):
        call("status")


def test_corrupt_result_and_changed_input(batch_run):
    db, directory, _ = batch_run
    for action in ["launch", "finish"]:
        batch.dispatch(db, directory, {"action": action, "task": "collect"})
    Path("fixtures/sample_shop/shop.py").write_text("changed")
    with pytest.raises(docker.Blocked, match="changed"):
        batch.dispatch(db, directory, {"action": "resume"})
    db.execute("UPDATE results SET body='{}'")
    with pytest.raises(docker.Blocked, match="receipt"):
        batch.checked(db)


def test_prevent_false_kills_and_crlf_regression():
    source = "def f(n):\r\n    return n >= 10\r\n"
    site = batch.mutate.generate(source.replace("\r\n", "\n"), "a", "p")[0]
    assert "> 10" in batch.mutation(source, site)[0]
    done = {"collect": {"suiteSha": "s"}, "baseline-1": {"skipSha": "n"}}
    for suite, skip, expected in [("z", "n", "COLLECTION"), ("s", "y", "INCONCLUSIVE"), ("s", "n", "KILLED")]:
        result = {"suiteSha": suite, "skipSha": skip, "outcome": "FAILED"}
        batch.normalize("m", result, done)
        assert result["outcome"] == expected
    with pytest.raises(docker.Blocked):
        batch.guard_setup("baseline-1", {"collect": {"outcome": "INFRA"}}, batch.SETUP)


@pytest.mark.parametrize("code,change,expected", [
    (1, {"passed": [], "failed": [["t", 5, True, "t.py"]]}, "FAILED"), (0, {}, "PASSED"),
    (1, {"errors": 1}, "INCONCLUSIVE"), (2, {"collection": 1}, "COLLECTION"),
    (5, {"ids": []}, "COLLECTION"), (0, {"passed": []}, "INCONCLUSIVE"),
    (125, {}, "INFRA"), (124, {}, "TIMEOUT"), (1, {}, "INFRA")])
def test_docker_classification(code, change, expected):
    data = {"ids": ["t"], "passed": ["t"], "failed": [], "skipped": [], "errors": 0, "collection": 0, **change}
    assert docker.classify(code, "FG_PYTEST " + json.dumps(data))["outcome"] == expected
    assert docker.classify(1, "untrusted assert")["outcome"] == "INFRA"
    assert docker.classify(0, "FG_PYTEST {")["outcome"] == "INFRA"


def test_docker_adapter_offline(monkeypatch, tmp_path):
    calls = []
    job = batch.job_info("b-test", "collect", 1, "a" * 32)
    def invoke(argv, **kwargs):
        calls.append(argv)
        labels = {f"falsegreen.{k}": str(job[k]) for k in ("task", "run", "attempt")}
        replies = {"image": "sha256:" + "a" * 64, "container": "b" * 64 + " running 0 " + json.dumps(labels),
                   "wait": "0", "logs": 'FG_PYTEST {"ids":["t"],"passed":[],"failed":[],"skipped":[],"errors":0,"collection":0}'}
        return subprocess.CompletedProcess(argv, 0, replies.get(argv[1], ""), "")
    monkeypatch.setattr(subprocess, "run", invoke)
    docker.launch({"image": docker.image("sample")}, job, tmp_path)
    argv = calls[-1]
    assert "--collect-only" in argv and "--rm" not in argv and "--detach" in argv
    assert argv[argv.index("--network") + 1] == "none" and "--read-only" in argv
    assert "--memory" in argv and "--pids-limit" in argv and "never" in argv
    item = docker.inspect(job)
    assert docker.finish({**item, "collect": True})["outcome"] == "COLLECTED"
    with pytest.raises(docker.Blocked, match="unrelated"):
        docker.inspect({**job, "task": "wrong"})
    def timeout(*args, **kwargs):
        if args[0] == "wait":
            raise subprocess.TimeoutExpired("wait", 1)
    monkeypatch.setattr(docker, "docker", timeout)
    assert docker.finish(item)["outcome"] == "TIMEOUT"


def test_batch_stdio(batch_run, monkeypatch, capsys):
    import io
    for run, expected in [("b-test", True), ("../x", False), ("b-missing", False)]:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"run": run, "action": "status"})))
        assert batch.main() == (0 if expected else 1)
        assert json.loads(capsys.readouterr().out)["ok"] is expected
