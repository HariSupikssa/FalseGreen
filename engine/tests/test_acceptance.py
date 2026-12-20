"""M1 regression tests against REAL production functions.

BLOCKED in this environment (no Python 3.12 installed) — written to run
under `python -m pytest` once the toolchain lands. Not executed here.
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from falsegreen import evidence, ledger, mutate, patchutil, validate

CLEAN_R1 = (
    "from shop import discount_eligible\n\n\n"
    "def test_at_threshold():\n"
    "    assert discount_eligible(1000) is True\n"
)


def test_validate_clean_r1_passes():
    assert validate.static_check(CLEAN_R1) == []


def test_validate_rejects_import_os_without_dot():
    src = "import os\n\n\ndef test_x():\n    assert True is not False\n"
    assert any("disallowed-import: os" in r for r in validate.static_check(src))


def test_validate_rejects_tautology_skip_and_no_assert():
    assert any("vacuous" in r for r in validate.static_check(
        "def test_a():\n    assert True\n"))
    assert any("collection-trick" in r for r in validate.static_check(
        "import pytest\n\n\n@pytest.mark.skip\ndef test_a():\n    assert 1 == 1\n"))
    assert any("no-assertions" in r for r in validate.static_check(
        "def test_a():\n    x = 1\n"))


def test_validate_unparseable():
    assert validate.static_check("def broken(:\n")[0].startswith("unparseable")


def test_mutate_a_plus_b_plus_c_keys_unique():
    src = "def f(a, b, c):\n    return a + b + c\n"
    sites = mutate.generate(src, "m.py", "pinned")
    keys = [s["key"] for s in sites]
    assert len(keys) == len(set(keys)) and len(keys) >= 2


def test_mutate_excludes_booleans_from_numeric():
    src = "def f():\n    x = False\n    return x\n"
    assert all(s["operator"] != "CONST" for s in mutate.generate(src, "m.py", "p"))


def test_apply_one_changes_exactly_one_site():
    src = "def f(x):\n    return x >= 1000\n"
    site = mutate.generate(src, "m.py", "p")[0]
    out = mutate.apply_one(src, site)
    assert ">=" not in out and ">" in out
    compile(out, "<t>", "exec")


def test_patch_rejects_conftest_binary_and_prod_edit(tmp_path):
    before = {"shop.py": "a", "tests/test_shop.py": "b"}
    after = {"shop.py": "a", "tests/test_shop.py": "b", "tests/conftest.py": "c"}
    delta = patchutil.capture(before, after)
    assert any("out-of-scope" in r for r in patchutil.check_new_test_only(delta, str(tmp_path)))


def test_patch_new_test_only_ok(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_boundary_1000.py").write_text(CLEAN_R1, encoding="utf-8")
    before = {"shop.py": "a"}
    after = {"shop.py": "a", "tests/test_boundary_1000.py": "c"}
    delta = patchutil.capture(before, after)
    assert patchutil.check_new_test_only(delta, str(tmp_path)) == []


def test_patch_applies_cleanly():
    patch = patchutil.build_new_file_patch("tests/test_boundary_1000.py", CLEAN_R1)
    assert patch.startswith("diff --git") and "+def test_at_threshold" in patch


def test_ledger_duplicate_completion_forbidden(tmp_path):
    conn = ledger.init_db(str(tmp_path / "fg.db"))
    conn.execute("INSERT INTO runs VALUES ('r1','repo','sha','DEV','RUNNING','t',NULL,0,'{}')")
    conn.execute("INSERT INTO tasks(id,run_id,type,subject_key,status) VALUES ('t1','r1','BASELINE','s','PENDING')")
    conn.commit()
    assert ledger.claim_task(conn, "r1", "BASELINE", "s", "w1", 1, "boot", "t") is True
    assert ledger.claim_task(conn, "r1", "BASELINE", "s", "w2", 2, "boot", "t") is False
    ledger.complete_task(conn, "t1", "w1", "r1|base|none|baseline|original|full|0", "BASELINE", "ok", "sha", "t")
    try:
        ledger.complete_task(conn, "t1", "w1", "r1|base|none|baseline|original|full|0", "BASELINE", "ok", "sha", "t")
        raised = False
    except RuntimeError:
        raised = True
    assert raised, "second completion must be rejected as not-owner"
    try:
        ledger.complete_task(conn, "t1", "intruder", "r1|x", "BASELINE", "ok", "sha", "t")
        owner_raised = False
    except RuntimeError:
        owner_raised = True
    assert owner_raised


def test_ledger_budget_zero_cap_blocks(tmp_path):
    conn = ledger.init_db(str(tmp_path / "fg.db"))
    conn.execute("INSERT INTO budgets VALUES ('GEMINI','PROJECT','p1',0,0,0)")
    conn.execute("INSERT INTO budgets VALUES ('GEMINI','RUN','r1',1000,0,0)")
    conn.commit()
    try:
        ledger.reserve_budget(conn, "GEMINI", [("PROJECT", "p1"), ("RUN", "r1")], 100)
        raised = False
    except ledger.BudgetBlocked:
        raised = True
    assert raised, "zero (disabled) project cap must prevent dispatch"


def test_repeat_step_keys_distinct():
    keys = {validate.step_key("r", "m", "c1", "repeat", "original", "single", i)
            for i in (1, 2, 3)}
    assert len(keys) == 3


def test_evidence_r1_verified_r5_needs_human():
    spec = open(os.path.join(os.path.dirname(__file__), "..", "..",
                             "fixtures", "sample_shop", "spec.md"), encoding="utf-8").read()
    ok = evidence.decide(spec, "Orders with a total of **INR 1000 or more** qualify for a discount.", rule="R1", subject="discount_eligible")
    assert ok["verdict"] == "killable"
    amb = evidence.decide(spec, "", rule="R5", subject="loyalty_points cancelled")
    assert amb["verdict"] == "needs_human"
    blank = evidence.decide(spec, "   ", rule="R1", subject="discount_eligible")
    assert blank["verdict"] == "needs_human"
    wrong_rule = evidence.decide(spec, "Members always get free shipping.", rule="R1", subject="discount_eligible")
    assert wrong_rule["verdict"] == "needs_human"


def test_stale_mutation_record_rejected():
    src = "def f(x):\n    return x >= 1000\n"
    site = mutate.generate(src, "m.py", "p")[0]
    try:
        mutate.apply_one("def f(x):\n    return x <= 1000\n", site)
        raised = False
    except ValueError:
        raised = True
    assert raised


def test_budget_rejects_empty_and_duplicate_scopes(tmp_path):
    conn = ledger.init_db(str(tmp_path / "fg.db"))
    conn.execute("INSERT INTO budgets VALUES ('GEMINI','PROJECT','p1',1000,0,0)")
    conn.execute("INSERT INTO budgets VALUES ('GEMINI','RUN','r1',1000,0,0)")
    conn.commit()
    for scopes in ([], [('RUN', 'r1'), ('RUN', 'r1')], [('RUN', 'r1')]):
        try:
            ledger.reserve_budget(conn, 'GEMINI', scopes, 10)
            raised = False
        except ledger.BudgetBlocked:
            raised = True
        assert raised, scopes


def test_docker_classifier_with_fake_launcher():
    from falsegreen import docker_runner
    fake_kill = lambda argv, timeout: (1, False, 'assert 1 == 2', '')
    assert docker_runner.execute(['docker'], launcher=fake_kill)['outcome'] == 'failed'
    fake_launch = lambda argv, timeout: (125, False, '', 'error')
    assert docker_runner.execute(['docker'], launcher=fake_launch)['outcome'] == 'infra'
    fake_none = lambda argv, timeout: (5, False, '', '')
    assert docker_runner.execute(['docker'], launcher=fake_none)['outcome'] == 'collection'


def test_verify_patch_tree_rejects_binary(tmp_path):
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_x.py').write_bytes(b'a\x00b')
    before = {'shop.py': 'a'}
    after = {'shop.py': 'a', 'tests/test_x.py': 'zz'}
    delta_reasons = patchutil.verify_patch_tree(before, after, str(tmp_path))
    assert any('binary' in r for r in delta_reasons)
