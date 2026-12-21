"""Preview a sample R1 test. No test execution or mutation scores."""
import ast
import hashlib
import json
import re
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from . import author_double, evidence, ledger, mutate, patchutil, report, validate

TARGET = "tests/test_discount_eligible_boundary.py"
QUOTE = "Orders with a total of **INR 1000 or more** qualify for a discount."


def _discount_site(source, sites):
    spans = []
    for fn in ast.parse(source).body:
        if not isinstance(fn, ast.FunctionDef) or fn.name != "discount_eligible":
            continue
        for stmt in fn.body:
            if not isinstance(stmt, ast.Return):
                continue
            test = stmt.value
            if (isinstance(test, ast.Compare)
                    and ast.unparse(test) == "total_inr >= 1000"):
                spans.append(f"{test.lineno}:{test.col_offset}-{test.end_lineno}:{test.end_col_offset}")
    matches = [s for s in sites if s["operator"] == "CMP"
               and s["replacement"] == "GtE->Gt" and s["span"] in spans]
    if len(matches) != 1:
        raise ValueError("expected one R1 discount boundary at INR 1000")
    return matches[0]


def run_simulation(root: str, run_id: str | None = None) -> dict:
    if run_id is None:
        run_id = "sim-" + uuid4().hex
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", run_id):
        raise ValueError("invalid simulation run ID")
    repo = Path(root) / "fixtures" / "sample_shop"
    spec_bytes = (repo / "spec.md").read_bytes()
    spec = spec_bytes.decode("utf-8")
    source = (repo / "shop.py").read_text(encoding="utf-8")
    spec_sha = hashlib.sha256(spec_bytes).hexdigest()
    sites = mutate.generate(source, "shop.py", spec_sha)
    selected = _discount_site(source, sites)
    mutate.apply_one(source, selected)  # in memory, compile only
    r1 = evidence.decide(spec, QUOTE, rule="R1", subject="discount_eligible")
    r5 = evidence.decide(spec, "", rule="R5", subject="loyalty_points cancelled")
    if r1["verdict"] != "killable" or r5["verdict"] != "needs_human":
        raise ValueError("sample evidence did not support the expected decisions")
    candidate = author_double.boundary_test("discount_eligible", 1000)
    reasons = validate.static_check(candidate)
    if reasons or not candidate.strip():
        raise ValueError(f"invalid preview test: {reasons}")
    if (repo / TARGET).exists() or (repo / TARGET).is_symlink():
        raise ValueError("preview test path already exists")
    patch = patchutil.build_new_file_patch(TARGET, "# simulation: true, unverified\n" + candidate)
    dest = Path(root) / "runs" / run_id
    dest.mkdir(parents=True, exist_ok=False)
    config = {"simulation": True, "spec_sha": spec_sha, "source_digest": selected["source_digest"],
              "r1": r1, "r5": r5, "selected": selected["key"], "quote": QUOTE}
    now = datetime.now(timezone.utc).isoformat()
    with closing(ledger.init_db(str(dest / "ledger.db"))) as conn:
        with conn:
            conn.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
                (run_id, "sample_shop", "unversioned", "SIMULATION", "COMPLETED",
                 now, now, 0, json.dumps(config)))
            for site in sites:
                conn.execute(
                    "INSERT INTO mutations VALUES (?,?,?,?,?,?,?)",
                    (site["key"], run_id, site["key"], "shop.py:" + site["span"],
                     site["operator"], site["replacement"], "UNEXECUTED"))
            conn.execute(
                "INSERT INTO candidates VALUES (?,?,?,?,?,?,?)",
                (run_id + "-preview", selected["key"], 1, None, patch, "UNVERIFIED", None))
        md = report.render_markdown(conn, run_id)
    # report.render_markdown already marks SIMULATION runs visibly.
    (dest / "report.md").write_text(md, encoding="utf-8", newline="\n")
    (dest / "preview.patch").write_text(patch, encoding="utf-8", newline="\n")
    return {"simulation": True, "run_id": run_id, "sites": len(sites), "boundary": [selected],
            "r1": r1, "r5": r5, "static_reasons": reasons, "patch": patch,
            "report_path": str(dest / "report.md"), "patch_path": str(dest / "preview.patch")}
