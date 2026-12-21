"""demo_run coverage WITHOUT Docker: stub the container launcher.

The stub returns canned pytest outcomes keyed on the disposable workdir
name, so run() exercises baselines, R1 survival, differential validation,
patch building and reporting end to end. Docker is never touched here.
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from falsegreen import demo_run  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "..", "..", "fixtures", "sample_shop")


def _stub(results: dict):
    def fake(argv, timeout=120):
        cmd = " ".join(argv)
        if "--collect-only" in argv:
            return 0, "test_a\ntest_b", ""
        for key, value in results.items():
            if key in cmd:
                return value
        return 0, "8 passed", ""
    return fake


def _proj(tmp_path):
    dest = tmp_path / "proj"
    shutil.copytree(FIX, dest / "fixtures" / "sample_shop")
    return dest


def test_run_accepted_with_stubbed_containers(tmp_path):
    real = demo_run._docker
    demo_run._docker = _stub({"cand-mutant": (1, "FAILED test_x - assert False", "")})
    try:
        out = demo_run.run(str(_proj(tmp_path)), run_id="stub-1")
    finally:
        demo_run._docker = real
    assert out["status"] == "accepted"
    assert out["survived"] is True
    assert out["decision"]["verdict"] == "killable"
    assert out["r5"]["verdict"] == "needs_human"
    assert out["candidate"]["on_mutant"] == "failed"
    assert out["candidate"]["repeats"] == ["passed"] * 3
    assert os.path.isfile(out["report"])
    assert os.path.isfile(os.path.join(os.path.dirname(out["report"]), "candidate.patch"))


def test_run_rejects_when_baseline_fails(tmp_path):
    real = demo_run._docker
    demo_run._docker = lambda argv, timeout=120: (2, "interrupted", "")
    try:
        out = demo_run.run(str(_proj(tmp_path)), run_id="stub-2")
    finally:
        demo_run._docker = real
    assert out["status"] == "baseline_failed"


def test_launcher_success_and_infra_code():
    import sys
    from falsegreen import demo_run, docker_runner
    code, out, _err = demo_run._docker([sys.executable, "--version"])
    assert code == 0 and "Python" in out
    res = docker_runner.execute(["docker"], launcher=lambda a, t: (125, False, "", "x"))
    assert res["outcome"] == "infra"


def test_run_rejects_weak_candidate(tmp_path):
    real = demo_run._docker
    # Mutant suite green AND candidate green on mutant: no differential proof.
    demo_run._docker = lambda argv, timeout=120: (0, "8 passed", "")
    try:
        out = demo_run.run(str(_proj(tmp_path)), run_id="stub-3")
    finally:
        demo_run._docker = real
    assert out["status"] == "rejected"
    assert "patch" not in out
