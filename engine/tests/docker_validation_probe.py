"""Manual Phase C validator check only. No provider, no live authoring credit."""
import json
from pathlib import Path
import sqlite3
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from falsegreen import author_double, batch, ledger, review


def probe(run, resume=None):
    if not run.startswith("b-") or not run.replace("-", "").isalnum():
        raise ValueError("Expected a sample batch ID")
    source = Path("runs", run, "ledger.db")
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as original:
        config = json.loads(original.execute("SELECT config_json FROM runs").fetchone()[0])
        case = review.select_case(original, config)
    if not case:
        raise ValueError("No recorded R1 survivor")
    if resume and (not resume.startswith("offline-double-") or not resume.replace("-", "").isalnum()):
        raise ValueError("Expected an offline proof ID")
    folder = Path("runs", resume or "offline-double-" + uuid.uuid4().hex[:12]).absolute()
    if folder.resolve() != folder:
        raise ValueError("Unsafe proof directory")
    note = {"source": run, "mutation": case["record"]["mutation"]["key"], "author": "offline-double",
            "triage": "offline fixture evidence", "livePhaseC": False, "providerCalls": 0}
    if resume:
        if json.loads((folder / "provenance.json").read_text()) != note:
            raise ValueError("Not the same offline probe")
    else:
        folder.mkdir()
        batch.write(folder / "provenance.json", batch.encode(note))
    sample = {"test_file": "tests/test_offline_probe.py",
              "test_source": author_double.boundary_test(case["subject"], 1000),
              "evidence_refs": [{"kind": "SPEC", "ref": "spec.md#R1",
                                 "quote": "Orders with a total of **INR 1000 or more** qualify for a discount."}],
              "confidence": "HIGH", "notes": "Existing offline test double; not a Tirion result"}
    worker = folder / "offline-worker"
    if not resume:
        batch.materialize({k: v.encode() for k, v in case["files"].items()}, worker)
        (worker / sample["test_file"]).write_bytes(sample["test_source"].encode())
    candidate = review.candidate_gate(worker, case, sample)
    db = ledger.init_db(str(folder / "ledger.db"))
    try:
        result = review.validate_candidate(db, folder, config, case, candidate)
        print(json.dumps({**note, "run": folder.name, "status": result["status"], "reason": result.get("reason"),
                          "steps": [s["outcome"] for s in result["steps"]], "sha256": result.get("sha256")}))
        return 0 if result["status"] == "accepted" else 1
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(probe(*sys.argv[1:]))
