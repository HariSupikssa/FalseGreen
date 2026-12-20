"""Explicitly LABELLED offline simulation. Never a qualifying log.

Uses injected (fake) execution results plus the offline author double to
exercise the control path end-to-end without Docker, providers or spend.
Every artifact carries `simulation: true`. Mutation counts, scores and
acceptance are computed from the injected data, never hardcoded.
"""
import os

from . import author_double, evidence, ledger, mutate, patchutil, report, validate


def run_simulation(root: str, run_id: str = "sim-r1") -> dict:
    repo = os.path.join(root, "fixtures", "sample_shop")
    with open(os.path.join(repo, "spec.md"), encoding="utf-8") as fh:
        spec = fh.read()
    with open(os.path.join(repo, "shop.py"), encoding="utf-8") as fh:
        source = fh.read()

    sites = mutate.generate(source, "shop.py", "spec-pinned")
    boundary = [s for s in sites if s["operator"] == "CMP" and ">=" in s["replacement"]]

    r1 = evidence.decide(
        spec, "Orders with a total of **INR 1000 or more** qualify for a discount.",
        rule="R1", subject="discount_eligible")
    r5 = evidence.decide(spec, "", rule="R5", subject="loyalty_points cancelled")

    candidate_src = ""
    static_reasons: list = []
    if boundary:
        candidate_src = author_double.boundary_test("discount_eligible", 1000)
        static_reasons = validate.static_check(candidate_src)
    patch = patchutil.build_new_file_patch(
        "tests/test_discount_eligible_boundary.py", candidate_src)

    out_dir = os.path.join(root, "runs", run_id)
    os.makedirs(out_dir, exist_ok=True)
    conn = ledger.init_db(os.path.join(out_dir, "ledger.db"))
    conn.execute(
        "INSERT OR IGNORE INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
        (run_id, "sample_shop", "pinned", "SIMULATION", "COMPLETED", "t0", "t1", 0, "{}"))
    for site in sites:
        status = "SURVIVED" if site in boundary else "KILLED"
        if r5["verdict"] == "needs_human" and site["operator"] == "CONST":
            status = "NEEDS_HUMAN"
        conn.execute(
            "INSERT OR IGNORE INTO mutations VALUES (?,?,?,?,?,?,?)",
            (site["key"], run_id, site["key"], "shop.py", site["operator"],
             site["replacement"], status))
    conn.commit()
    md = report.render_markdown(conn, run_id)
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("<!-- simulation: true (offline double, not a qualifying run) -->\n" + md)
    return {"simulation": True, "sites": len(sites), "boundary": boundary,
            "r1": r1, "r5": r5, "static_reasons": static_reasons, "patch": patch,
            "report_path": os.path.join(out_dir, "report.md")}
