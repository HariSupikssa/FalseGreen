"""CLI coverage: every command's blocked + happy paths (no Docker needed)."""
import hashlib
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from typer.testing import CliRunner  # noqa: E402

from falsegreen.cli import app  # noqa: E402
from falsegreen import simulate  # noqa: E402

runner = CliRunner()
FIX = os.path.join(os.path.dirname(__file__), "..", "..", "fixtures", "sample_shop")


def blocked_of(result, command: str):
    assert result.exit_code == 3, result.output
    body = json.loads(result.output)
    assert body["cli_version"] == "fg-cli/1"
    assert body["command"] == command
    assert body["status"] == "blocked"


def test_inspect_ok_and_missing(tmp_path):
    ok = runner.invoke(app, ["inspect", str(tmp_path)])
    assert ok.exit_code == 0 and '"status": "ok"' in ok.output
    blocked_of(runner.invoke(app, ["inspect", str(tmp_path / "nope")]), "inspect")


def test_baseline_missing_repo_and_unwired(tmp_path):
    blocked_of(runner.invoke(app, ["baseline", str(tmp_path / "nope")]), "baseline")
    blocked_of(runner.invoke(app, ["baseline", str(tmp_path)]), "baseline")


def test_mutate_ok_and_missing():
    ok = runner.invoke(app, ["mutate",
                             os.path.join(FIX, "spec.md"),
                             os.path.join(FIX, "shop.py")])
    assert ok.exit_code == 0, ok.output
    body = json.loads(ok.output)
    assert body["status"] == "ok" and body["count"] == len(body["sites"]) >= 10
    assert any(s["replacement"] == "GtE->Gt" for s in body["sites"])
    blocked_of(runner.invoke(app, ["mutate", "nope.md", "nope.py"]), "mutate")


def test_unwired_commands_block(tmp_path):
    blocked_of(runner.invoke(app, ["run-mutant", "k"]), "run-mutant")
    blocked_of(runner.invoke(app, ["validate", str(tmp_path / "nope.py")]), "validate")
    blocked_of(runner.invoke(app, ["validate", os.path.join(FIX, "shop.py")]), "validate")
    blocked_of(runner.invoke(app, ["patch", "r1"]), "patch")
    blocked_of(runner.invoke(app, ["run", str(tmp_path / "nope")]), "run")
    blocked_of(runner.invoke(app, ["run", str(tmp_path)]), "run")
    blocked_of(runner.invoke(app, ["report", "nope", "--root", str(tmp_path)]), "report")
    blocked_of(runner.invoke(app, ["resume", "nope", "--root", str(tmp_path)]), "resume")
    blocked_of(runner.invoke(app, ["simulate", "--root", str(tmp_path / "empty")]), "simulate")


def test_simulate_ok_and_report_resume(tmp_path):
    dest = tmp_path / "proj"
    shutil.copytree(FIX, dest / "fixtures" / "sample_shop")
    ok = runner.invoke(app, ["simulate", "--root", str(dest)])
    assert ok.exit_code == 0, ok.output
    body = json.loads(ok.output)
    assert body["status"] == "ok" and body["simulation"] is True
    run_id = body["run_id"]
    rep = runner.invoke(app, ["report", run_id, "--root", str(dest)])
    assert rep.exit_code == 0, rep.output
    md = json.loads(rep.output)["markdown"]
    assert "OFFLINE SIMULATION" in md
    assert "simulation: true" in md


def test_report_unknown_run_blocked(tmp_path):
    from falsegreen import ledger
    db = tmp_path / 'ledger.db'
    ledger.init_db(str(db))
    blocked_of(runner.invoke(app, ['report', 'ghost', '--root', str(tmp_path)]), 'report')


def test_spec_sha_tracks_exact_file_bytes(tmp_path):
    from falsegreen.cli import spec_sha_of_file

    spec = tmp_path / 'spec.md'
    for content in (b'R1: discount >= 1000\r\n', b'R1: discount >= 1000\n'):
        spec.write_bytes(content)
        assert spec_sha_of_file(str(spec)) == hashlib.sha256(content).hexdigest()


def test_report_empty_ledger_blocked(tmp_path):
    from falsegreen import ledger
    run_dir = tmp_path / 'runs' / 'ghost'
    run_dir.mkdir(parents=True)
    ledger.init_db(str(run_dir / 'ledger.db'))
    blocked_of(runner.invoke(app, ['report', 'ghost', '--root', str(tmp_path)]), 'report')


def test_resume_ok(tmp_path):
    run_dir = tmp_path / "runs" / "r9"
    run_dir.mkdir(parents=True)
    (run_dir / "checkpoint.json").write_text('{"step": 2}', encoding="utf-8")
    ok = runner.invoke(app, ["resume", "r9", "--root", str(tmp_path)])
    assert ok.exit_code == 0
    assert json.loads(ok.output)["checkpoint"] == {"step": 2}


def test_simulate_module_marks_report_and_patch(tmp_path):
    dest = tmp_path / "proj"
    shutil.copytree(FIX, dest / "fixtures" / "sample_shop")
    result = simulate.run_simulation(str(dest))
    assert result["simulation"] is True
    assert result["r5"]["verdict"] == "needs_human"
    assert len(result["boundary"]) == 1
