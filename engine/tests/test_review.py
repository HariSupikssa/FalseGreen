"""Offline evidence, budget and validation tests. No API keys or network."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from falsegreen import author_double, batch, ledger, review
from falsegreen.batch_docker import Blocked

QUOTE = "Orders with a total of **INR 1000 or more** qualify for a discount."
REF = {"ref": "spec.md#R1", "quote": QUOTE, "kind": "SPEC"}
DECISION = {"verdict": "killable", "confidence": "HIGH", "evidence_refs": [REF]}


@pytest.fixture
def offline_case():
    root = Path(__file__).resolve().parents[2] / "fixtures/sample_shop"
    files = {k: (root / k).read_text(encoding="utf8") for k in ["shop.py", "spec.md", "tests/test_shop.py"]}
    site = batch.mutate.generate(files["shop.py"], "shop.py", "offline")[0]
    return {"record": {"mutation": site, "pin": "offline", "execution": {"collected": 8}},
            "files": files, "subject": "discount_eligible", "rule": "R1"}


def test_r1_exact_quotes_and_r5_policy_without_a_fake_survivor(offline_case):
    assert review.evidence_gate(offline_case, DECISION)["verdict"] == "killable"
    # Policy input only, not a mutation result or a survivor.
    assert review.evidence_gate({"rule": "R5", "subject": "loyalty_points cancelled"}, DECISION) == review.HUMAN
    for change in [{"confidence": "LOW"}, {"verdict": "likely_equivalent"}, {"needs_human": True},
                   {"evidence_refs": []}, {"evidence_refs": [{**REF, "ref": "spec.md#R5"}]},
                   {"evidence_refs": [{**REF, "quote": QUOTE[:-1]}]}, {"evidence_refs": [REF, REF]}]:
        assert review.evidence_gate(offline_case, {**DECISION, **change}) == review.HUMAN


def test_request_budget_replay_and_uncertainty(tmp_path, offline_case):
    db = ledger.init_db(str(tmp_path / "account.db"))
    reserve = lambda prompt, amount: review.reserve(db, "b-test", offline_case, "GEMINI", prompt, amount)
    with pytest.raises(ledger.BudgetBlocked):
        reserve("test", 3)
    assert not db.execute("SELECT * FROM model_requests").fetchall()
    for provider in ["GEMINI", "TIRION"]:
        db.executemany("INSERT INTO budgets VALUES(?,?,?,5,0,0)",
                       [(provider, "PROJECT", "falsegreen"), (provider, "RUN", "b-test")])
    db.commit()
    with pytest.raises(ledger.BudgetBlocked):
        reserve("test", 6)
    rid = reserve("test", 5)["id"]
    with pytest.raises(Blocked):
        reserve("test", 5)
    review.settle(db, rid, DECISION)
    assert reserve("test", 5)["cached"] == DECISION
    assert review.stored(db, "b-test", offline_case, "GEMINI") == DECISION
    with pytest.raises(Blocked):
        reserve("changed", 5)
    rid = review.reserve(db, "b-test", offline_case, "TIRION", "author", 4)["id"]
    assert review.settle(db, rid, None)["state"] == "OUTCOME_UNKNOWN"
    with pytest.raises(Blocked):
        review.reserve(db, "b-test", offline_case, "TIRION", "author", 4)
    assert db.execute("SELECT SUM(reserved_micros) FROM budgets").fetchone()[0] == 18
    db.close()


def test_candidate_gate(tmp_path, offline_case):
    worker = tmp_path / "isolated"
    batch.materialize({k: v.encode() for k, v in offline_case["files"].items()}, worker)
    source = author_double.boundary_test("discount_eligible", 1000)
    item = {**DECISION, "test_source": source, "notes": "offline", "test_file": "tests/test_new.py"}
    (worker / item["test_file"]).write_text(source, encoding="utf8", newline="")
    assert review.candidate_gate(worker, offline_case, item)["test_source"] == source
    for change in [{"test_file": "../test_other.py"}, {"notes": 1}, {"test_source": source + "\n"},
                   {"confidence": "LOW"}, {"evidence_refs": []}]:
        with pytest.raises(Blocked):
            review.candidate_gate(worker, offline_case, {**item, **change})
    (worker / "shop.py").write_text("changed")
    with pytest.raises(Blocked):
        review.candidate_gate(worker, offline_case, item)
    (worker / ".git").mkdir()
    with pytest.raises(Blocked):
        review.candidate_gate(worker, offline_case, item)
    for change in ["import os\n", "from shop import *\n", "x = 5\n"]:
        with pytest.raises(Blocked):
            review.test_shape(change + source)
    for bad in [source.replace("1000", "999"), source.replace("is True", "or True"),
                source.replace("from shop", "from other"), source.replace("discount_eligible(1000)", "True")]:
        with pytest.raises(Blocked):
            review.test_shape(bad)


def test_candidate_only_reads_the_runs_own_workspace(tmp_path, offline_case, monkeypatch):
    monkeypatch.setattr(review, "select_case", lambda db, config: offline_case)
    source = author_double.boundary_test("discount_eligible", 1000)
    item = {**DECISION, "test_source": source, "notes": "offline", "test_file": "tests/test_new.py"}
    request = {"action": "review-candidate", "response": item}
    worker = tmp_path / "review-worker" / "target"
    worker.parent.mkdir()
    batch.materialize({k: v.encode() for k, v in offline_case["files"].items()}, worker)
    new_test = worker / item["test_file"]
    new_test.write_bytes(source.encode())
    assert review.review(None, tmp_path, {}, request)["test_source"] == source
    for path in (str(worker), str(tmp_path / "missing"), "../other", None):
        with pytest.raises(Blocked, match="Workspace overrides"):
            review.review(None, tmp_path, {}, {**request, "workspace": path})

    # A junction must not be followed, even if its contents would look valid.
    with monkeypatch.context() as patch:
        patch.setattr(Path, "is_junction", lambda path: path == worker / "tests")
        patch.setattr(review.patchutil, "manifest", lambda root: pytest.fail("read through junction"))
        with pytest.raises(Blocked, match="^Invalid worker workspace$"):
            review.review(None, tmp_path, {}, request)

    # The caller gets the same rejection for a mismatched, missing or non-file entry.
    for change in (lambda: new_test.write_bytes(b"different"), new_test.unlink, new_test.mkdir):
        change()
        with pytest.raises(Blocked, match="^Invalid worker workspace$"):
            review.review(None, tmp_path, {}, request)


@pytest.mark.parametrize("bad_stage", ["collected", "pass_original", "fail_mutant", "pass_restored",
                                       "repeat_2", "full_suite", None])
def test_differential_gate_offline(tmp_path, offline_case, monkeypatch, bad_stage):
    db = ledger.init_db(str(tmp_path / "steps.db"))
    candidate = {"test_file": "tests/test_new.py", "test_source": author_double.boundary_test("discount_eligible", 1000),
                 "evidence_refs": [REF]}
    files = {k: v.encode() for k, v in offline_case["files"].items()}
    monkeypatch.setattr(batch, "verify_inputs", lambda config: files.copy())
    runtime = batch.runtime
    sessions = {}
    def start(config, job, path, tests):
        sessions[job["name"]] = {"id": job["owner"], "task": job["task"], "ids": tests}
    def result(container):
        stage = container["task"]
        ids = container["ids"]
        out = {"outcome": "PASSED", "suiteSha": batch.digest(json.dumps(ids)), "passed": 1}
        if stage == "collected":
            out["outcome"] = "COLLECTED"
        if stage == "fail_mutant":
            out.update(outcome="FAILED", failed=[[ids[0], 5, True, candidate["test_file"]]])
        if stage == "full_suite":
            out.update(collected=9, passed=9)
        if stage == bad_stage:
            if stage == "fail_mutant":
                out["failed"][0][1] = 99
            else:
                out["outcome"] = "TIMEOUT"
        return out
    monkeypatch.setattr(runtime, "launch", start)
    monkeypatch.setattr(runtime, "finish", result)
    monkeypatch.setattr(runtime, "inspect", lambda job: sessions.get(job["name"]))
    monkeypatch.setattr(runtime, "docker", lambda *a, **kw: None)
    outcome = review.validate_candidate(db, tmp_path, {}, offline_case, candidate)
    if bad_stage:
        assert outcome["reason"] == bad_stage and not (tmp_path / "candidate.patch").exists()
    else:
        assert outcome["status"] == "accepted" and outcome["sonar"] == "unscanned"
        assert batch.digest((tmp_path / "candidate.patch").read_text()) == outcome["sha256"]
        monkeypatch.setattr(runtime, "finish", lambda c: pytest.fail("completed validation was repeated"))
        assert review.validate_candidate(db, tmp_path, {}, offline_case, candidate) == outcome
    db.close()
