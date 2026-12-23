"""Triage verdicts and differential validation of Tirion-authored regression tests.

A candidate is ACCEPTED only if it passes on the original code, FAILS on the
mutant, passes three repeats (flake check) and leaves the full suite green.
The patch it produces touches test files only.
"""
import hashlib
import json
import os
import shutil

from . import mutate, patchutil, sweep, validate

MAX_ATTEMPTS = 3
VERDICT_STATUS = {"killable": "NEEDS_TEST", "equivalent": "EQUIVALENT", "needs_human": "NEEDS_HUMAN"}


def record_verdict(conn, run_id: str, key: str, verdict: str, rationale: str) -> str:
    if verdict not in VERDICT_STATUS:
        raise ValueError(f"unknown verdict: {verdict}")
    cur = conn.execute("UPDATE mutations SET status=? WHERE id=? AND run_id=? AND status='SURVIVED'",
                       (VERDICT_STATUS[verdict], key, run_id))
    if cur.rowcount == 1:  # a repeated call after a restart is a no-op, not a duplicate row
        conn.execute("INSERT INTO evidence_items VALUES (?,?,?,?,?,?,?)",
                     (f"ev-{key}", key, "triage", "llm-triage",
                      hashlib.sha256(rationale.encode()).hexdigest(), "model", rationale[:2000]))
    conn.commit()
    return VERDICT_STATUS[verdict]


def _with_test(repo, dest, source_rel, mutated, rel, test_source):
    sweep.make_workdir(repo, dest, source_rel, mutated)
    path = os.path.join(dest, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(test_source)
    return dest


def validate_candidate(conn, run_dir: str, run_id: str, key: str, test_source: str, repo: str,
                       allowed_imports: set, runner=sweep.docker_pytest) -> dict:
    row = conn.execute("SELECT diff, status FROM mutations WHERE id=? AND run_id=?", (key, run_id)).fetchone()
    if row is None:
        raise ValueError(f"unknown mutation {key}")
    site = json.loads(row[0])
    source_rel = site["path"]
    if row[1] == "KILLED_BY_TEST":
        return {"verdict": "already_accepted", "key": key}
    number = conn.execute("SELECT COALESCE(MAX(candidate_no),0)+1 FROM candidates WHERE mutation_id=?",
                          (key,)).fetchone()[0]
    reasons = validate.static_check(test_source, allowed_imports=allowed_imports)
    stages = {}
    if not reasons:
        with open(os.path.join(repo, *source_rel.split("/")), encoding="utf-8") as fh:
            source = fh.read()
        rel = f"tests/test_fg_{key}.py"
        work = os.path.join(run_dir, "work", f"cand-{key}-{number}")
        try:
            def run(label, mutated):
                dest = _with_test(repo, f"{work}-{label}", source_rel, mutated, rel, test_source)
                try:
                    return runner(run_id, f"c-{key}-{label}", dest, [rel] if label != "full" else [])["outcome"]
                finally:
                    shutil.rmtree(dest, ignore_errors=True)
            stages["original"] = run("orig", None)
            if stages["original"] == "passed":
                stages["mutant"] = run("mut", mutate.apply_one(source, site))
                if stages["mutant"] == "failed":
                    stages["repeats"] = [run(f"rep{i}", None) for i in range(3)]
                    if all(r == "passed" for r in stages["repeats"]):
                        stages["full"] = run("full", None)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        ok = (stages.get("original") == "passed" and stages.get("mutant") == "failed"
              and stages.get("full") == "passed")
        if not ok:
            reasons = [f"differential: {json.dumps(stages)}"]
    status = "REJECTED" if reasons else "ACCEPTED"
    conn.execute("INSERT OR IGNORE INTO candidates VALUES (?,?,?,?,?,?,?)",
                 (f"cand-{key}-{number}", key, number, None, test_source, status,
                  "; ".join(reasons)[:500] or None))
    patch_path = None
    if status == "REJECTED" and number >= MAX_ATTEMPTS:  # stop burning model calls on a stubborn mutant
        conn.execute("UPDATE mutations SET status='NEEDS_HUMAN' WHERE id=?", (key,))
    if status == "ACCEPTED":
        conn.execute("UPDATE mutations SET status='KILLED_BY_TEST' WHERE id=?", (key,))
        os.makedirs(os.path.join(run_dir, "patches"), exist_ok=True)
        patch_path = os.path.join(run_dir, "patches", f"{key}.patch")
        with open(patch_path, "w", encoding="utf-8") as fh:
            fh.write(patchutil.build_new_file_patch(rel, test_source))
    conn.commit()
    sweep.log(run_dir, "candidate", key=key, number=number, status=status, reasons=reasons, stages=stages)
    return {"verdict": status.lower(), "key": key, "reasons": reasons, "patch": patch_path}
