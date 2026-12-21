"""Real M1 vertical slice on the sample, executed ONLY in Docker.

baseline x2 -> mutation sites -> R1 mutant (>= to >) executed -> survivor
-> evidence decision -> offline author double candidate -> differential
validation in Docker -> test-only patch -> ledger + morning report.
Production tree is never mutated: all work happens in disposable copies.
"""
import json
import os
import shutil
import subprocess
import uuid

from . import author_double, docker_runner, evidence, ledger, mutate, patchutil, report, validate

PYTEST_IDS_CMD = ["python", "-m", "pytest", "-q"]


def _docker(argv, timeout=120):
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    return done.returncode, done.stdout, done.stderr


def _run_pytest(run_id, task, workdir_abs, ids=None):
    argv = docker_runner.run_argv(run_id, task, 1, workdir_abs, ids or [])
    code, out, err = _docker(argv)
    outcome = docker_runner.PYTEST_OUTCOMES.get(code, "infra")
    if code in (125, 126, 127):
        outcome = "infra"
    return {"outcome": outcome, "exit_code": code, "stdout_tail": out[-800:], "stderr_tail": err[-400:]}


def _copy_sample(root, dest):
    src = os.path.join(root, "fixtures", "sample_shop")
    shutil.copytree(src, dest)
    return dest


def run(root: str, run_id: str | None = None) -> dict:
    run_id = run_id or ("run-" + uuid.uuid4().hex[:12])
    run_dir = os.path.join(root, "runs", run_id)
    os.makedirs(run_dir, exist_ok=False)
    work = os.path.join(run_dir, "work")
    os.makedirs(work)

    spec_path = os.path.join(root, "fixtures", "sample_shop", "spec.md")
    src_path = os.path.join(root, "fixtures", "sample_shop", "shop.py")
    with open(spec_path, encoding="utf-8") as fh:
        spec = fh.read()
    with open(src_path, encoding="utf-8") as fh:
        source = fh.read()
    pristine_digest = docker_runner.tree_digest(os.path.join(root, "fixtures", "sample_shop"))

    conn = ledger.init_db(os.path.join(run_dir, "ledger.db"))
    conn.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
                 (run_id, "sample_shop", pristine_digest[:16], "EXECUTION", "RUNNING",
                  "t0", None, 0, "{}"))
    conn.commit()

    base_dir = _copy_sample(root, os.path.join(work, "baseline"))
    baselines = [_run_pytest(run_id, "baseline", os.path.abspath(base_dir)) for _ in range(2)]
    if any(b["outcome"] != "passed" for b in baselines):
        return {"run_id": run_id, "status": "baseline_failed", "baselines": baselines}

    sites = mutate.generate(source, "shop.py", pristine_digest)
    r1_sites = [s for s in sites if s["operator"] == "CMP" and s["replacement"] == "GtE->Gt"
                and s["span"].startswith("5:")]
    if len(r1_sites) != 1:
        return {"run_id": run_id, "status": "r1_site_missing", "sites": len(sites)}
    r1 = r1_sites[0]
    mutant_src = mutate.apply_one(source, r1)

    mut_dir = _copy_sample(root, os.path.join(work, "mutant"))
    with open(os.path.join(mut_dir, "shop.py"), "w", encoding="utf-8") as fh:
        fh.write(mutant_src)
    mutant_result = _run_pytest(run_id, "mutant-r1", os.path.abspath(mut_dir))
    survived = mutant_result["outcome"] == "passed"

    decision = evidence.decide(
        spec, "Orders with a total of **INR 1000 or more** qualify for a discount.",
        rule="R1", subject="discount_eligible")
    r5 = evidence.decide(spec, "", rule="R5", subject="loyalty_points cancelled")

    candidate = author_double.boundary_test("discount_eligible", 1000)
    static_reasons = validate.static_check(candidate)
    cand_rel = "tests/test_discount_eligible_boundary.py"

    def run_candidate(code_dir):
        with open(os.path.join(code_dir, cand_rel.replace("/", os.sep)), "w", encoding="utf-8") as fh:
            fh.write(candidate)
        return _run_pytest(run_id, "candidate", os.path.abspath(code_dir),
                           [cand_rel + "::test_discount_eligible_at_exact_threshold"])

    orig_dir = _copy_sample(root, os.path.join(work, "cand-orig"))
    on_original = run_candidate(orig_dir)
    mut2_dir = _copy_sample(root, os.path.join(work, "cand-mutant"))
    with open(os.path.join(mut2_dir, "shop.py"), "w", encoding="utf-8") as fh:
        fh.write(mutant_src)
    on_mutant = run_candidate(mut2_dir)
    repeats = [run_candidate(_copy_sample(root, os.path.join(work, f"cand-rep{i}")))
               for i in range(3)]
    full = _run_pytest(run_id, "cand-full", os.path.abspath(orig_dir))

    accepted = (survived and decision["verdict"] == "killable" and not static_reasons
                and on_original["outcome"] == "passed"
                and on_mutant["outcome"] == "failed"
                and all(r["outcome"] == "passed" for r in repeats)
                and full["outcome"] == "passed")
    patch = patchutil.build_new_file_patch(cand_rel, candidate) if accepted else ""

    for site in sites:
        status = "UNEXECUTED"
        if site["key"] == r1["key"]:
            status = "SURVIVED" if survived else "KILLED"
        conn.execute("INSERT OR IGNORE INTO mutations VALUES (?,?,?,?,?,?,?)",
                     (site["key"], run_id, site["key"], "shop.py", site["operator"],
                      site["replacement"], status))
    conn.execute("UPDATE runs SET status=? WHERE id=?",
                 ("COMPLETED" if accepted else "COMPLETED_WITH_REJECTIONS", run_id))
    conn.commit()
    md = report.render_markdown(conn, run_id)
    with open(os.path.join(run_dir, "report.md"), "w", encoding="utf-8") as fh:
        fh.write(md)
    if patch:
        with open(os.path.join(run_dir, "candidate.patch"), "w", encoding="utf-8") as fh:
            fh.write(patch)
    result = {"run_id": run_id, "status": "accepted" if accepted else "rejected",
              "pristine_digest": pristine_digest, "sites": len(sites),
              "r1_mutation_key": r1["key"], "survived": survived,
              "baselines": [b["outcome"] for b in baselines],
              "mutant_suite": mutant_result["outcome"],
              "decision": decision, "r5": r5,
              "candidate": {"on_original": on_original["outcome"],
                            "on_mutant": on_mutant["outcome"],
                            "repeats": [r["outcome"] for r in repeats],
                            "full_suite": full["outcome"]},
              "author": "offline-double (not a model)",
              "report": os.path.join(run_dir, "report.md")}
    with open(os.path.join(run_dir, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
    return result
