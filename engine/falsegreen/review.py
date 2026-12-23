"""Phase C: pinned evidence, one-shot requests and a constrained test-only patch."""
import ast
import hashlib
import json
import stat
import subprocess
import tempfile
from contextlib import closing
from itertools import chain
from pathlib import Path

from . import batch, evidence, ledger, patchutil, validate
from .batch_docker import Blocked

HUMAN = {"verdict": "needs_human"}
MODELS = {"GEMINI": "google:gemini-2.5-flash", "TIRION": "tirion-headless"}


def select_case(db, config):
    done = batch.checked(db)
    if db.execute("SELECT status FROM runs").fetchone()[0] != "COMPLETED" or set(done) != set(config["jobs"]):
        raise Blocked("Complete Phase B before requesting review")
    if config["target"] != "sample":
        return None
    files = batch.verify_inputs(config)
    for item in batch.survivors(config, done):
        site = item["mutation"]
        if site["replacement"] == "GtE->Gt" and "-    return total_inr >= 1000\n" in item["diff"]:
            return {"record": item, "rule": "R1", "subject": "discount_eligible",
                    "files": {k: v.decode() for k, v in files.items() if k != "tests/conftest.py"}}
    return None


def evidence_gate(case, response):
    if not case or case["rule"] != "R1" or case["subject"] != "discount_eligible":
        return HUMAN
    if not isinstance(response, dict) or response.get("verdict") != "killable" or \
            response.get("confidence") != "HIGH" or response.get("needs_human", False) is not False:
        return HUMAN
    refs = response.get("evidence_refs")
    if not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict):
        return HUMAN
    ref = refs[0]
    spec = case["files"]["spec.md"]
    quote = ref.get("quote")
    if (ref.get("kind") != "SPEC" or ref.get("ref") != "spec.md#R1" or not isinstance(quote, str)
            or quote not in spec.splitlines() or "1000" not in quote
            or not ("or more" in quote or ">=" in quote)):
        return HUMAN
    if evidence.decide(spec, quote, case["rule"], case["subject"])["verdict"] != "killable":
        return HUMAN
    return {"verdict": "killable", "evidence_refs": [{"kind": "SPEC", "ref": "spec.md#R1", "quote": quote}]}


def check_tree(root, case, candidate):
    # Inspect the two permitted levels without following worker-created links
    # or descending into unexpected directories (including .git and runs/work).
    for folder in (root.parent, root, root / "tests"):
        if not stat.S_ISDIR(folder.lstat().st_mode) or folder.is_junction():
            raise Blocked("Unsafe workspace")
    expected = set(case["files"]) | {candidate["test_file"]}
    for path in chain(root.iterdir(), (root / "tests").iterdir()):
        if path == root / "tests":
            continue
        if path.relative_to(root).as_posix() not in expected:
            raise Blocked("Unexpected worker edit")
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 32768:
            raise Blocked("Unsafe worker file")
    before = {k: batch.digest(v) for k, v in case["files"].items()}
    after = patchutil.manifest(str(root))
    if patchutil.verify_patch_tree(before, after, str(root)) or \
            after.get(candidate["test_file"]) != batch.digest(candidate["test_source"]):
        raise Blocked("Proposed and actual worker edits differ")


def test_shape(source):
    if not source.endswith("\n") or "\r" in source or len(source) > 4096 or validate.static_check(source):
        raise Blocked("Unsafe or vacuous test")
    tree = ast.parse(source)
    if len(tree.body) != 2:
        raise Blocked("Only one import and one test permitted")
    imp, fn = tree.body
    if not (isinstance(imp, ast.ImportFrom) and imp.module == "shop" and not imp.level and
            len(imp.names) == 1 and imp.names[0].name == "discount_eligible" and not imp.names[0].asname and
            isinstance(fn, ast.FunctionDef) and not fn.decorator_list and not fn.returns and
            not list(ast.iter_child_nodes(fn.args)) and len(fn.body) == 1 and isinstance(fn.body[0], ast.Assert)):
        raise Blocked("Require one direct assertion and the allowlisted Sample Shop import")
    assertion = fn.body[0]
    call = assertion.test
    if isinstance(call, ast.Compare) and len(call.ops) == 1 and isinstance(call.ops[0], (ast.Is, ast.Eq)) \
            and isinstance(call.comparators[0], ast.Constant) and call.comparators[0].value is True:
        call = call.left
    if not (assertion.msg is None and isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id == "discount_eligible" and not call.keywords and len(call.args) == 1
            and isinstance(call.args[0], ast.Constant) and call.args[0].value == 1000):
        raise Blocked("Assertion must directly exercise the reviewed boundary")
    return fn.name, assertion.lineno


def candidate_gate(root, case, result):
    if not isinstance(result, dict) or not isinstance(result.get("test_file"), str) or \
            not patchutil.TEST_FILE_RE.fullmatch(result["test_file"]) or not isinstance(result.get("test_source"), str) or \
            not isinstance(result.get("notes"), str) or evidence_gate(case, {**result, "verdict": "killable"}) == HUMAN:
        raise Blocked("Malformed or unsupported candidate")
    try:
        check_tree(root, case, result)
    except (OSError, Blocked):
        raise Blocked("Invalid worker workspace") from None
    test_shape(result["test_source"])
    return {k: result[k] for k in ("test_file", "test_source", "evidence_refs")}


def request_id(run, case, provider):
    return batch.digest('|'.join([run, case['record']['mutation']['key'], provider]))


def reserve(account, run, case, provider, prompt, amount):
    """Reserve once against the operator's shared project AND per-run grants."""
    rid = request_id(run, case, provider)
    key = batch.digest(prompt)
    account.execute("CREATE TABLE IF NOT EXISTS review_results(id TEXT PRIMARY KEY, body TEXT NOT NULL)")
    row = account.execute("SELECT state,prompt_sha,response_sha FROM model_requests WHERE id=?", (rid,)).fetchone()
    if row:
        if row[0] != "COMPLETED" or row[1] != key:
            raise Blocked("Previous request unresolved or input changed; human review required")
        body = account.execute("SELECT body FROM review_results WHERE id=?", (rid,)).fetchone()
        if not body or batch.digest(body[0]) != row[2]:
            raise Blocked("Corrupt provider receipt")
        return {"id": rid, "cached": json.loads(body[0])}
    if type(amount) is not int or amount <= 0:
        raise Blocked("Provider disabled: no positive approved cap")
    # The INSERT and both UPDATEs commit together in reserve_budget. A crash
    # from this point onward must not authorize another call on resume.
    with account:
        account.execute("INSERT OR IGNORE INTO runs VALUES (?,?,?,'C','REVIEW',?,NULL,0,'{}')",
                        (run, "sample", case["record"]["pin"], batch.now()))
        account.execute("INSERT INTO model_requests(id,run_id,ledger,purpose,model,state,est_cost_micros,"
                        "charged_micros,prompt_sha,billing_account) VALUES(?,?,?,?,?,'IN_FLIGHT',?,0,?,'project')",
                        (rid, run, provider, case["record"]["mutation"]["key"], MODELS[provider], amount, key))
        ledger.reserve_budget(account, provider, [("PROJECT", "falsegreen"), ("RUN", run)], amount)
    return {"id": rid}


def settle(account, rid, result):
    state, sha = "OUTCOME_UNKNOWN", None
    with account:
        if result is not None:
            body = batch.encode(result)
            sha = batch.digest(body)
            state = "COMPLETED"
            account.execute("INSERT INTO review_results VALUES(?,?)", (rid, body))
        updated = account.execute("UPDATE model_requests SET state=?,response_sha=? WHERE id=? AND state='IN_FLIGHT'",
                                  (state, sha, rid))
        if updated.rowcount != 1:
            raise Blocked("No active provider request")
    # No estimated charge is presented as actual cost. Keep the reservation
    # until the operator reconciles the provider's billing receipt.
    return {"id": rid, "state": state}


def stored(account, run, case, provider):
    row = account.execute("SELECT body,response_sha FROM model_requests JOIN review_results USING(id) "
                          "WHERE id=? AND state='COMPLETED'", (request_id(run, case, provider),)).fetchone()
    if not row or batch.digest(row[0]) != row[1]:
        raise Blocked("Missing or changed provider receipt")
    return json.loads(row[0])


def review(db, directory, config, request):
    case = select_case(db, config)
    action = request["action"]
    if action == "review-case":
        return case
    if not case:
        raise Blocked("No eligible survivor")
    if action == "review-evidence":
        return evidence_gate(case, request.get("response"))
    if action == "review-candidate":
        # Never inspect a caller-selected path, even to report whether it exists.
        if "workspace" in request:
            raise Blocked("Workspace overrides are not permitted")
        return candidate_gate(directory / "review-worker" / "target", case, request["response"])
    provider = "TIRION" if action == "review-validate" else request["provider"]
    if provider not in MODELS:
        raise Blocked("Unknown provider")
    path = directory.parent / "provider-account" / "ledger.db"
    if not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1:
        raise Blocked("Missing operator-provisioned shared provider budget ledger")
    with closing(ledger.connect(str(path))) as account:
        if action == "review-validate":
            accepted = stored(account, directory.name, case, "TIRION")
            if request["candidate"] != accepted:
                raise Blocked("Candidate differs from recorded Tirion response")
            return validate_candidate(db, directory, config, case, accepted)
        if action == "review-reserve":
            if provider == "TIRION" and stored(account, directory.name, case, "GEMINI").get("verdict") != "killable":
                raise Blocked("No supported triage decision")
            return reserve(account, directory.name, case, provider, request["prompt"], request["cap"])
        rid = request_id(directory.name, case, provider)
        if action != "review-settle" or rid != request["id"]:
            raise Blocked("Wrong request identity")
        return settle(account, rid, request.get("result"))


def valid_step(stage, result, nodeid, line, count):
    if stage == "full_suite":
        return result["outcome"] == "PASSED" and result["passed"] == result["collected"] == count + 1
    if result.get("suiteSha") != batch.digest(json.dumps([nodeid])):
        return False
    if stage == "collected":
        return result["outcome"] == "COLLECTED"
    if stage == "fail_mutant":
        return result["outcome"] == "FAILED" and result["failed"] == [[nodeid, line, True, nodeid.split("::")[0]]]
    return result["outcome"] == "PASSED" and result["passed"] == 1


def stage_result(db, directory, config, case, candidate, stage, nodeid):
    from . import batch_docker as runtime
    sha = batch.digest(batch.encode(candidate))
    step = validate.step_key(directory.name, case["record"]["mutation"]["key"], sha, stage,
                             "mutant" if stage == "fail_mutant" else "original",
                             "full" if stage == "full_suite" else "single")
    db.execute("CREATE TABLE IF NOT EXISTS validation_steps(step TEXT PRIMARY KEY,owner TEXT,body TEXT)")
    with db:
        db.execute("INSERT OR IGNORE INTO validation_steps VALUES(?,?,NULL)", (step, batch.digest(step)[:32]))
    owner, saved = db.execute("SELECT owner,body FROM validation_steps WHERE step=?", (step,)).fetchone()
    job = batch.job_info(directory.name, stage, 1, owner)
    job["collect"] = stage == "collected"
    workspace = directory / job["name"]
    if saved:
        return json.loads(saved)
    container = runtime.inspect(job)
    if not container:
        files = batch.verify_inputs(config)
        if stage == "fail_mutant":
            altered, _ = batch.mutation(files["shop.py"].decode(), case["record"]["mutation"])
            files["shop.py"] = altered.encode()
        files[candidate["test_file"]] = candidate["test_source"].encode()
        if workspace.exists():
            batch.cleanup(directory, job, None)
        batch.materialize(files, workspace)
        runtime.launch(config, job, workspace, [] if stage == "full_suite" else [nodeid])
        container = runtime.inspect(job)
    if not container:
        raise Blocked("No matching validation container")
    result = runtime.finish({**container, "collect": job["collect"]})
    result.update(stage=stage, container=container["id"], ended=batch.now())
    with db:
        db.execute("UPDATE validation_steps SET body=? WHERE step=?", (batch.encode(result), step))
    batch.cleanup(directory, job, container["id"])
    return result


def validate_candidate(db, directory, config, case, candidate):
    name, source = candidate["test_file"], candidate["test_source"]
    if not patchutil.TEST_FILE_RE.fullmatch(name) or name in batch.verify_inputs(config):
        raise Blocked("Unsafe patch path")
    if evidence_gate(case, {**candidate, "verdict": "killable", "confidence": "HIGH"}) == HUMAN:
        raise Blocked("Missing supporting evidence")
    function, line = test_shape(source)
    nodeid = name + "::" + function
    count = case["record"]["execution"]["collected"]
    result = {"sonar": "unscanned", "status": "rejected", "steps": []}
    for stage in validate.ACCEPTANCE_STAGES[1:]:
        row = stage_result(db, directory, config, case, candidate, stage, nodeid)
        result["steps"].append(row)
        if not valid_step(stage, row, nodeid, line, count):
            result["reason"] = stage
            batch.write(directory / "validation.json", batch.encode(result))
            return result
    patch = patchutil.build_new_file_patch(name, source)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "sample"
        batch.materialize(batch.verify_inputs(config), root)
        before = patchutil.manifest(root)
        for args in (["--check"], []):
            # Preserve the exact tested LF bytes regardless of global Windows Git settings.
            subprocess.run(["git", "-c", "core.autocrlf=false", "apply", *args, "-"], cwd=root, input=patch.encode(),
                           capture_output=True, timeout=15, check=True)
        after = patchutil.manifest(root)
        if patchutil.verify_patch_tree(before, after, str(root)) or after.get(name) != batch.digest(source):
            raise Blocked("Patch did not apply exactly")
    batch.write(directory / "candidate.patch", patch)
    result.update(status="accepted", patch="candidate.patch", sha256=batch.digest(patch))
    batch.write(directory / "validation.json", batch.encode(result))
    return result
