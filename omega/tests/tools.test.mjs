// Tests against REAL production functions in omega/src/tools.ts.
// Run: node --experimental-strip-types --test omega/tests/tools.test.mjs
// (Node >=22.6 type stripping; tools.ts uses erasable syntax only.)
import assert from "node:assert/strict";
import test from "node:test";

import { assertBoundary, BoundaryError, runTirion, tirionArgv, unscannedScan } from "../src/tools.ts";

test("assertBoundary accepts a complete envelope", () => {
  assert.doesNotThrow(() =>
    assertBoundary({ cli_version: "fg-cli/1", command: "mutate", status: "ok" }));
});

test("assertBoundary rejects version-only object", () => {
  assert.throws(() => assertBoundary({ cli_version: "fg-cli/1" }), BoundaryError);
});

test("assertBoundary rejects mismatched version", () => {
  assert.throws(
    () => assertBoundary({ cli_version: "fg-cli/0", command: "mutate", status: "ok" }),
    /boundary mismatch/,
  );
});

test("assertBoundary rejects unknown command and empty status", () => {
  assert.throws(
    () => assertBoundary({ cli_version: "fg-cli/1", command: "rm-rf", status: "ok" }),
    BoundaryError,
  );
  assert.throws(
    () => assertBoundary({ cli_version: "fg-cli/1", command: "mutate", status: "" }),
    BoundaryError,
  );
});

test("assertBoundary rejects unknown status and array payload", () => {
  assert.throws(
    () => assertBoundary({ cli_version: "fg-cli/1", command: "mutate", status: "banana" }),
    /unknown engine status/,
  );
  assert.throws(
    () => assertBoundary({ cli_version: "fg-cli/1", command: "mutate", status: "ok", payload: [1, 2] }),
    /plain object/,
  );
});

test("assertBoundary accepts blocked status (typed, never fake ok)", () => {
  assert.doesNotThrow(() =>
    assertBoundary({ cli_version: "fg-cli/1", command: "run-mutant", status: "blocked" }));
});

test("runTirion runs an absolute binary without PATH lookup", async () => {
  const r = await runTirion({ bin: process.execPath, argv: ["--version"], timeoutSecs: 15 });
  assert.equal(r.blocked, false);
  assert.equal(r.exitCode, 0);
  assert.equal(r.timedOut, false);
  assert.match(r.stdoutShaInput, /v\d+\.\d+/);
});

test("runTirion refuses a relative binary without spawning", async () => {
  const r = await runTirion({ bin: "tirion", argv: ["--version"], timeoutSecs: 15 });
  assert.equal(r.blocked, true);
  assert.equal(r.exitCode, null);
  assert.match(r.blockReason ?? "", /absolute/);
});

test("runTirion reports a missing absolute binary as blocked", async () => {
  const missing = process.platform === "win32"
    ? "C:\\nonexistent-fg-worker-xyz\\tirion.exe"
    : "/nonexistent-fg-worker-xyz/tirion";
  const r = await runTirion({ bin: missing, argv: [], timeoutSecs: 15 });
  assert.equal(r.blocked, true);
  assert.equal(r.exitCode, null);
});

test("unscannedScan never claims verification", () => {
  const s = unscannedScan("repo", "abc123", "patch9");
  assert.equal(s.state, "unscanned");
  assert.equal(s.analysisId, undefined);
});

test("tirionArgv uses literal @file tokens and denies network", () => {
  const argv = tirionArgv({
    worktree: "runs/work/c1", taskFile: "task.md",
    schemaFile: "schemas/candidate-result.schema.json",
    resultFile: "runs/work/c1/result.json", sessionId: "fg-c1-1",
    timeoutSecs: 300,
  });
  assert.ok(argv.includes("@task.md"));
  assert.ok(argv.includes("@schemas/candidate-result.schema.json"));
  assert.ok(argv.includes("--output-schema-retries"));
  assert.ok(argv.includes("0"));
  assert.ok(!argv.includes("--allow-network"));
});
