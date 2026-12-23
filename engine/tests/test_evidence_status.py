"""Tests for tools/evidence_status.py render()."""
import importlib.util
import json
import os

_SPEC = importlib.util.spec_from_file_location(
    "evidence_status",
    os.path.join(os.path.dirname(__file__), "..", "..", "tools", "evidence_status.py"),
)
evidence_status = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(evidence_status)


def _log(tmp_path, lines):
    path = tmp_path / "run.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def test_two_hour_gap_counts_as_stopped(tmp_path):
    out = evidence_status.render(_log(tmp_path, [
        json.dumps({"ts": "2026-01-01T00:00:00Z", "event": "watch"}),
        json.dumps({"ts": "2026-01-01T02:00:00Z", "event": "watch"}),
    ]), "r-gap")
    assert "Active: 0.00 h" in out
    assert "2.00 h stopped" in out


def test_malformed_json_line_is_unparseable(tmp_path):
    out = evidence_status.render(_log(tmp_path, [
        json.dumps({"ts": "2026-01-01T00:00:00Z", "event": "watch"}),
        "not json {",
    ]), "r-bad")
    assert "Unparseable log lines: 1" in out
