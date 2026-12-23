"""Private, compile-only Omega diagnostic. Never import or execute the fixture."""
import hashlib
import json
import sys
from pathlib import Path

from . import mutate

PROTOCOL = "fg-omega/1"
SAMPLE = Path("fixtures/sample_shop/shop.py")


def _check_record(record: dict, source: str, spec_sha: str) -> dict:
    if not isinstance(record, dict) or set(record) != {
        "key", "source_digest", "operator", "span", "op_index", "replacement"
    }:
        raise ValueError("invalid mutation record")
    if (type(record["op_index"]) is not int or record["op_index"] < 0
            or record["operator"] not in mutate.OPERATORS
            or not all(isinstance(record[k], str) for k in record if k != "op_index")):
        raise ValueError("invalid mutation fields")
    expected = mutate.stable_key(
        spec_sha + mutate.source_digest(source), SAMPLE.as_posix(), record["operator"],
        record["span"], record["op_index"], record["replacement"],
    )
    if record["key"] != expected:
        raise ValueError("mutation identity mismatch")
    # apply_one verifies the source digest, compiles and checks the one-site change.
    if mutate.apply_one(source, record) == source:
        raise ValueError("unchanged mutant")
    return {"mutationId": expected, "compiled": True, "testsExecuted": 0}


def dispatch(operation: str, request: dict) -> dict:
    if not isinstance(request, dict) or request.get("protocol") != PROTOCOL:
        raise ValueError("invalid protocol")
    raw = SAMPLE.read_bytes()
    spec_sha = hashlib.sha256(SAMPLE.with_name("spec.md").read_bytes()).hexdigest()
    if (request.get("sourceSha") != hashlib.sha256(raw).hexdigest()
            or request.get("specSha") != spec_sha):
        raise ValueError("changed sample inputs")
    source = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    if operation == "discover":
        sites = mutate.generate(source, SAMPLE.as_posix(), spec_sha)
        if not sites:
            raise ValueError("no mutation sites")
        return {"count": len(sites), "record": sites[0]}
    if operation == "check":
        return _check_record(request.get("record"), source, spec_sha)
    raise ValueError("invalid operation")


def main() -> int:
    if sys.version_info[:2] != (3, 12):
        return 3
    try:
        operation = sys.argv[1]
        result = dispatch(operation, json.load(sys.stdin))
    except (IndexError, OSError, ValueError, SyntaxError, TypeError, OverflowError, RecursionError) as exc:
        # Do not serialize source, paths, stdin or provider environment into the log.
        print(json.dumps({"protocol": PROTOCOL, "status": "error", "reason": type(exc).__name__}))
        return 2
    print(json.dumps({"protocol": PROTOCOL, "operation": operation, "status": "ok", **result}))
    return 0
