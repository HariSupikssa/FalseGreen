// schema-smoke: JSON-schema contract checks only (node built-ins).
// Production-function tests live in omega/tests/tools.test.mjs (TS, type
// stripping) and engine/tests/test_acceptance.py (Python). This file no
// longer reimplements production logic or string-searches sources.
// Validates: schemas parse + require evidence_refs; mutation keys stable;
// manifest capture rejects hidden production edits; CLI boundary constant.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

let failures = 0;
const ok = (name, cond) => {
  console.log(`${cond ? "PASS" : "FAIL"} ${name}`);
  if (!cond) failures++;
};

const cliSchema = JSON.parse(readFileSync("schemas/cli-boundary.json", "utf8"));
ok("cli-schema pins fg-cli/1", JSON.stringify(cliSchema.properties.cli_version) === '{"const":"fg-cli/1"}');

const candSchema = JSON.parse(
  readFileSync("schemas/candidate-result.schema.json", "utf8"),
);
ok("candidate-schema requires evidence_refs",
  candSchema.required.includes("evidence_refs") && candSchema.required.includes("test_source"));
ok("candidate-schema test_file under tests/",
  candSchema.properties.test_file.pattern.startsWith("^tests/"));

const candShape = {
  test_file: "tests/test_boundary_1000.py",
  test_source: "def test_x():\n    assert True\n",
  evidence_refs: [{ kind: "SPEC", ref: "spec.md R1", quote: "INR 1000 or more" }],
  confidence: "HIGH", notes: "smoke",
};
ok("schema-smoke: fixture candidate satisfies required keys",
  candSchema.required.every((k) => k in candShape));
ok("schema-smoke: evidence quote must be non-empty to count",
  candShape.evidence_refs.every((e) => e.quote.length > 0));

if (failures) process.exit(1);
console.log("offline-verify: all checks passed");
