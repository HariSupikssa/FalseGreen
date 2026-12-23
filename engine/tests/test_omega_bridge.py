"""Real in-memory mutation bridge, with no pytest execution of a mutant."""
import hashlib
import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from falsegreen import mutate, omega_bridge as bridge


@pytest.fixture
def request_body(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bridge.SAMPLE.parent.mkdir(parents=True)
    source = b'raise RuntimeError("never import target")\r\ndef f(n):\r\n    return n >= 10\r\n'
    spec = b'Limit: 10\r\n'
    bridge.SAMPLE.write_bytes(source)
    bridge.SAMPLE.with_name("spec.md").write_bytes(spec)
    return {"protocol": bridge.PROTOCOL, "sourceSha": hashlib.sha256(source).hexdigest(),
            "specSha": hashlib.sha256(spec).hexdigest()}


def test_check_uses_the_existing_record_without_rediscovery(request_body, monkeypatch):
    result = bridge.dispatch("discover", request_body)
    assert result["count"] == 2
    record = result["record"]
    monkeypatch.setattr(mutate, "generate", lambda *_: pytest.fail("discovery repeated"))
    assert bridge.dispatch("check", {**request_body, "record": record}) == {
        "mutationId": record["key"], "compiled": True, "testsExecuted": 0,
    }
    assert hashlib.sha256(bridge.SAMPLE.read_bytes()).hexdigest() == request_body["sourceSha"]


@pytest.mark.parametrize("field", ["sourceSha", "specSha", "protocol"])
def test_changed_inputs_are_refused(request_body, field):
    with pytest.raises(ValueError):
        bridge.dispatch("discover", {**request_body, field: "wrong"})


@pytest.mark.parametrize("change", [{"key": "0" * 16}, {"replacement": "other"}, {"operator": "bogus"},
                                     {"op_index": False}, {"source_digest": "stale"}, {"extra": True}])
def test_wrong_record_is_refused(request_body, change):
    record = bridge.dispatch("discover", request_body)["record"]
    with pytest.raises(ValueError):
        bridge.dispatch("check", {**request_body, "record": {**record, **change}})


def test_missing_record_unknown_operation_and_empty_discovery(request_body, monkeypatch):
    with pytest.raises(ValueError, match="record"):
        bridge.dispatch("check", request_body)
    with pytest.raises(ValueError, match="operation"):
        bridge.dispatch("run", request_body)
    monkeypatch.setattr(mutate, "generate", lambda *_: [])
    with pytest.raises(ValueError, match="no mutation sites"):
        bridge.dispatch("discover", request_body)


def test_stdio_envelope_and_redacted_error(request_body, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["bridge", "discover"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request_body)))
    assert bridge.main() == 0
    data = json.loads(capsys.readouterr().out)
    assert data["operation"] == "discover" and data["status"] == "ok" and data["count"] == 2
    monkeypatch.setattr(sys, "stdin", io.StringIO("not JSON: private input"))
    assert bridge.main() == 2
    assert json.loads(capsys.readouterr().out) == {
        "protocol": bridge.PROTOCOL, "status": "error", "reason": "JSONDecodeError",
    }
