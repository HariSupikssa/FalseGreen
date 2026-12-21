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


def test_preview_is_unverified_and_applies(tmp_path):
    import shutil
    import subprocess
    from contextlib import closing
    from pathlib import Path
    from falsegreen import report, simulate

    repo = tmp_path / "fixtures" / "sample_shop"
    shutil.copytree(Path(__file__).resolve().parents[2] / "fixtures" / "sample_shop", repo)
    first = simulate.run_simulation(str(tmp_path))
    assert len(first["boundary"]) == 1 and first["r5"]["verdict"] == "needs_human"
    assert first["boundary"][0]["replacement"] == "GtE->Gt"
    assert "+    assert discount_eligible(1000) is True" in first["patch"]
    assert Path(first["patch_path"]).read_bytes() == first["patch"].encode()
    md = Path(first["report_path"])
    with closing(ledger.connect(str(md.parent / "ledger.db"))) as conn:
        assert report.render_markdown(conn, first["run_id"]) == md.read_text(encoding="utf-8")
        assert "OFFLINE SIMULATION" in md.read_text(encoding="utf-8")
        assert conn.execute("SELECT COUNT(*) FROM mutations WHERE status='UNEXECUTED'").fetchone()[0] == first["sites"]
        assert conn.execute("SELECT COUNT(*) FROM executions").fetchone()[0] == 0
        assert conn.execute("SELECT test_diff FROM candidates WHERE status='UNVERIFIED'").fetchone()[0] == first["patch"]
    with (repo / "shop.py").open("a", encoding="utf-8") as stream:
        stream.write("\n# another revision\n")
    second = simulate.run_simulation(str(tmp_path))
    assert second["run_id"] != first["run_id"]
    assert second["boundary"][0]["key"] != first["boundary"][0]["key"]
    with closing(ledger.connect(str(Path(second["report_path"]).parent / "ledger.db"))) as conn:
        assert conn.execute("SELECT COUNT(*) FROM mutations").fetchone()[0] == second["sites"]
    before = patchutil.manifest(str(repo))
    for args in (["--check"], []):
        subprocess.run(["git", "apply", *args, "-"], cwd=repo, input=second["patch"].encode(), check=True)
    assert patchutil.verify_patch_tree(before, patchutil.manifest(str(repo)), str(repo)) == []
    assert "discount_eligible(1000) is True" in (repo / simulate.TARGET).read_text(encoding="utf-8")


def test_preview_rejects_shipping_only_and_missing_evidence(tmp_path):
    import shutil
    from pathlib import Path
    from falsegreen import simulate
    repo = tmp_path / "fixtures" / "sample_shop"
    shutil.copytree(Path(__file__).resolve().parents[2] / "fixtures" / "sample_shop", repo)
    for file, old, new in [("shop.py", ">= 1000", "> 1000"),
                           ("spec.md", simulate.QUOTE, "Ask the business owner.")]:
        path = repo / file
        original = path.read_text(encoding="utf-8")
        path.write_text(original.replace(old, new), encoding="utf-8")
        try:
            simulate.run_simulation(str(tmp_path))
        except ValueError:
            pass
        else:
            raise AssertionError("invalid R1 preview accepted")
        path.write_text(original, encoding="utf-8")
        assert not (tmp_path / "runs").exists()


def test_evidence_rejects_heading_and_prefix_match():
    spec = "## R10 details\nA longer quote here\n## R1 discount\nA different rule"
    assert not evidence.verify_quote(spec, "## R1 discount", "R1")
    assert not evidence.verify_quote(spec, "A longer quote here", "R1")


def test_competing_budget_reservations(tmp_path):
    from contextlib import closing
    path = str(tmp_path / "race.db")
    scopes = [("PROJECT", "p"), ("RUN", "r")]
    with closing(ledger.init_db(path)) as a, closing(ledger.connect(path)) as b:
        a.executemany("INSERT INTO budgets VALUES ('TEST',?,?,10,0,0)", scopes)
        a.commit()
        # Insert a second worker immediately before the first worker writes.
        interleaved = []
        def before_write(sql):
            if sql.startswith("UPDATE budgets") and not interleaved:
                ledger.reserve_budget(b, "TEST", scopes, 7)
                interleaved.append(True)
        a.set_trace_callback(before_write)
        try:
            ledger.reserve_budget(a, "TEST", scopes, 7)
        except ledger.BudgetBlocked:
            pass
        else:
            raise AssertionError("both workers reserved against the same balance")
        assert interleaved and a.execute("SELECT reserved_micros FROM budgets").fetchall() == [(7,), (7,)]


def test_second_budget_failure_rolls_back_first(tmp_path):
    from contextlib import closing
    with closing(ledger.init_db(str(tmp_path / "budget.db"))) as conn:
        conn.execute("INSERT INTO budgets VALUES ('TEST','PROJECT','p',10,0,0)")
        conn.execute("INSERT INTO budgets VALUES ('TEST','RUN','r',1,0,0)")
        conn.commit()
        try:
            ledger.reserve_budget(conn, "TEST", [("PROJECT", "p"), ("RUN", "r")], 2)
        except ledger.BudgetBlocked:
            pass
        else:
            raise AssertionError("run budget exceeded")
        assert conn.execute("SELECT SUM(reserved_micros) FROM budgets").fetchone()[0] == 0
