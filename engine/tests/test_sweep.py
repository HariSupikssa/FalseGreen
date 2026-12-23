"""Sweep, resume and candidate validation, with Docker replaced by a fake runner."""
import json
import os
import sqlite3

import pytest
from typer.testing import CliRunner

from falsegreen import candidate, cli, ledger, sweep

SOURCE = "def big(x):\n    return x >= 10\n"
GOOD_TEST = "from pkg import big\n\n\ndef test_big_boundary():\n    assert big(10) is True\n"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "target"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / ".git").mkdir()
    (root / "src" / "pkg.py").write_text(SOURCE, encoding="utf-8")
    return str(root)


def fake_runner(survive_when_const_changed=True):
    """Suite 'catches' a mutant unless it only changed the constant 10 -> 11."""
    def run(run_id, label, workdir, extra=()):
        text = open(os.path.join(workdir, "src", "pkg.py"), encoding="utf-8").read()
        if label.startswith("c-"):
            if label.endswith("-mut"):
                return {"outcome": "failed", "exit_code": 1}
            return {"outcome": "passed", "exit_code": 0}
        if "11" in text and survive_when_const_changed:
            return {"outcome": "passed", "exit_code": 0}
        return {"outcome": "passed" if ">= 10" in text else "failed", "exit_code": 0}
    return run


def do_sweep(repo, tmp_path, **kw):
    run_dir = str(tmp_path / "runs" / "r1")
    return run_dir, sweep.sweep(repo, "src/pkg.py", run_dir, "r1", "pin123", runner=kw.pop("runner", fake_runner()), **kw)


def test_sweep_classifies_and_logs(repo, tmp_path):
    run_dir, result = do_sweep(repo, tmp_path)
    assert result["status"] == "done" and result["remaining"] == 0
    assert result["mutants"]["SURVIVED"] == 1 and result["mutants"]["KILLED"] == 1
    events = [json.loads(line) for line in open(os.path.join(run_dir, "run.log"), encoding="utf-8")]
    assert events[0]["event"] == "start" and events[-1]["event"] == "sweep_done"
    assert all("ts" in e for e in events)


def test_resume_never_repeats_finished_work(repo, tmp_path):
    run_dir, first = do_sweep(repo, tmp_path, limit=1)
    assert first["status"] == "partial" and first["ran"] == 1
    conn = ledger.connect(os.path.join(run_dir, "ledger.db"))
    stuck = conn.execute("SELECT subject_key FROM tasks WHERE type='mutant' AND status='PENDING' LIMIT 1").fetchone()[0]
    ledger.claim_task(conn, "r1", "mutant", stuck, "dead-worker", 1, "h", "t")  # simulated kill -9
    conn.close()
    os.makedirs(os.path.join(run_dir, "work", stuck, "src"))  # kill -9 also leaves the half-used copy behind
    calls = []
    base = fake_runner()

    def counting(run_id, label, workdir, extra=()):
        calls.append(label)
        return base(run_id, label, workdir, extra)

    _, second = do_sweep(repo, tmp_path, runner=counting)
    assert second["status"] == "done"
    assert "baseline" not in calls and len(calls) == len(set(calls))
    conn = ledger.connect(os.path.join(run_dir, "ledger.db"))
    assert conn.execute("SELECT COUNT(*) FROM interruptions").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM step_receipts WHERE step_key LIKE '%|mutant|%'").fetchone()[0] == first["ran"] + second["ran"]


def test_baseline_failure_stops_before_any_mutant(repo, tmp_path):
    def broken(run_id, label, workdir, extra=()):
        return {"outcome": "failed", "exit_code": 1, "stderr_tail": ""}
    _, result = do_sweep(repo, tmp_path, runner=broken)
    assert result["status"] == "baseline_failed"


def test_max_seconds_pauses(repo, tmp_path):
    _, result = do_sweep(repo, tmp_path, max_seconds=-1)
    assert result["status"] == "partial" and result["ran"] == 0


@pytest.mark.parametrize("outcome,expected", [
    ("passed", "SURVIVED"), ("failed", "KILLED"), ("inconclusive", "KILLED"),
    ("timeout", "KILLED"), ("infra", "INCONCLUSIVE"), ("collection", "INCONCLUSIVE")])
def test_classify(outcome, expected):
    assert sweep.classify({"outcome": outcome}) == expected


def test_docker_pytest_kills_container_on_timeout(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(sweep.docker_runner, "execute", lambda argv, timeout_s, **k: {"outcome": "timeout"})

    class Done:
        stdout = "abc123\n"

    def fake_run(argv, **kw):
        calls.append(argv)
        return Done()
    monkeypatch.setattr(sweep.subprocess, "run", fake_run)
    assert sweep.docker_pytest("r", "m-1", str(tmp_path))["outcome"] == "timeout"
    assert calls[-1][:2] == ["docker", "kill"]


def test_docker_pytest_passthrough(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(sweep.docker_runner, "execute",
                        lambda argv, timeout_s, **k: seen.update(argv=argv) or {"outcome": "passed"})
    assert sweep.docker_pytest("r", "m-1", str(tmp_path), ["tests/x.py"])["outcome"] == "passed"
    assert "no:cacheprovider" in seen["argv"] and seen["argv"][-1] == "tests/x.py"


def test_survivors_verdict_and_candidate(repo, tmp_path):
    run_dir, _ = do_sweep(repo, tmp_path)
    conn = ledger.connect(os.path.join(run_dir, "ledger.db"))
    items = sweep.survivors(conn, "r1", repo)
    assert len(items) == 1 and items[0]["function"] == "big" and "-    return x >= 10" in items[0]["diff"]
    key = items[0]["key"]
    assert candidate.record_verdict(conn, "r1", key, "killable", "boundary at 10") == "NEEDS_TEST"
    assert candidate.record_verdict(conn, "r1", key, "killable", "again") == "NEEDS_TEST"  # idempotent
    assert conn.execute("SELECT COUNT(*) FROM evidence_items").fetchone()[0] == 1
    assert sweep.survivors(conn, "r1", repo) == []
    assert len(sweep.survivors(conn, "r1", repo, "NEEDS_TEST")) == 1
    with pytest.raises(ValueError):
        candidate.record_verdict(conn, "r1", key, "maybe", "x")

    res = candidate.validate_candidate(conn, run_dir, "r1", key, GOOD_TEST, repo,
                                       {"pkg", "pytest"}, runner=fake_runner())
    assert res["verdict"] == "accepted" and open(res["patch"], encoding="utf-8").read().startswith("diff --git")
    assert conn.execute("SELECT status FROM mutations WHERE id=?", (key,)).fetchone()[0] == "KILLED_BY_TEST"
    again = candidate.validate_candidate(conn, run_dir, "r1", key, GOOD_TEST, repo, {"pkg"},
                                         runner=fake_runner())
    assert again["verdict"] == "already_accepted"


def test_candidate_rejections(repo, tmp_path):
    run_dir, _ = do_sweep(repo, tmp_path)
    conn = ledger.connect(os.path.join(run_dir, "ledger.db"))
    key = sweep.survivors(conn, "r1", repo)[0]["key"]
    bad = candidate.validate_candidate(conn, run_dir, "r1", key, "import os\n\ndef test_x():\n    assert os\n",
                                       repo, {"pkg"}, runner=fake_runner())
    assert bad["verdict"] == "rejected" and "disallowed-import" in bad["reasons"][0]

    def mutant_survives(run_id, label, workdir, extra=()):
        return {"outcome": "passed", "exit_code": 0}
    weak = candidate.validate_candidate(conn, run_dir, "r1", key, GOOD_TEST, repo, {"pkg"},
                                        runner=mutant_survives)
    assert weak["verdict"] == "rejected" and "differential" in weak["reasons"][0]
    assert conn.execute("SELECT COUNT(*) FROM candidates WHERE status='REJECTED'").fetchone()[0] == 2
    with pytest.raises(ValueError):
        candidate.validate_candidate(conn, run_dir, "r1", "nope", GOOD_TEST, repo, {"pkg"})


def test_cli_commands(repo, tmp_path, monkeypatch):
    runner = CliRunner()
    run_dir, _ = do_sweep(repo, tmp_path)
    root = str(tmp_path)
    out = runner.invoke(cli.app, ["survivors", repo, "r1", "--root", root])
    payload = json.loads(out.stdout)
    assert out.exit_code == 0 and payload["count"] == 1
    key = payload["items"][0]["key"]
    out = runner.invoke(cli.app, ["verdict", "r1", key, "killable", "boundary", "--root", root])
    assert json.loads(out.stdout)["mutation_status"] == "NEEDS_TEST"
    assert runner.invoke(cli.app, ["verdict", "r1", key, "bogus", "x", "--root", root]).exit_code == 3
    assert runner.invoke(cli.app, ["survivors", repo, "nope", "--root", root]).exit_code == 3
    assert runner.invoke(cli.app, ["sweep", repo, "src/missing.py", "r1", "--root", root]).exit_code == 3
    assert runner.invoke(cli.app, ["check-candidate", repo, "r1", key, "missing.py", "--root", root]).exit_code == 3
    test_file = tmp_path / "t.py"
    test_file.write_text(GOOD_TEST, encoding="utf-8")
    monkeypatch.setattr(candidate.sweep, "docker_pytest", fake_runner())
    monkeypatch.setattr(candidate, "validate_candidate", lambda *a, **k: {"verdict": "accepted", "key": key})
    out = runner.invoke(cli.app, ["check-candidate", repo, "r1", key, str(test_file),
                                  "--root", root, "--allow-import", "pkg"])
    assert out.exit_code == 0 and json.loads(out.stdout)["verdict"] == "accepted"
    monkeypatch.setattr(cli, "repo_pin", lambda r: "pin")
    monkeypatch.setattr("falsegreen.sweep.sweep", lambda *a, **k: {"status": "done"})
    assert runner.invoke(cli.app, ["sweep", repo, "src/pkg.py", "r2", "--root", root]).exit_code == 0


def test_repo_pin_falls_back_to_digest(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    assert len(cli.repo_pin(str(tmp_path))) == 64


def test_site_context_module_level():
    source = "LIMIT = 5\n\n\ndef f():\n    return 1\n"
    site = next(s for s in sweep.mutate.generate(source, "m.py", "p") if s["operator"] == "CONST")
    assert sweep.site_context(source, site)["function"] == "<module>"
    _ = sqlite3


def test_report_never_claims_zero_spend_when_untracked(tmp_path):
    from falsegreen import report
    conn = sweep.open_run(str(tmp_path), "r1", "repo", "pin")
    assert "Model spend charged (micros): not tracked" in report.render_markdown(conn, "r1")
