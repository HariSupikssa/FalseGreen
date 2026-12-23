// npm test builds the production modules before running these tests.
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { tmpdir } from "node:os";
import test from "node:test";

import { assertBoundary, BoundaryError, runTirion, tirionArgv, unscannedScan } from "../dist/tools.js";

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

test("worker scratch space is private, unique and cleaned on success and failure", async () => {
  const probe = `
    const fs = require('node:fs');
    const dir = require('node:os').tmpdir();
    fs.writeFileSync(require('node:path').join(dir, 'child.txt'), 'test', { flag: 'wx' });
    console.log(JSON.stringify({ dir, permissions: fs.statSync(dir).mode & 0o077 }));
    process.exitCode = Number(process.argv[1]);
  `;
  const dirs = new Set();
  for (const code of [0, 1]) {
    const result = await runTirion({ bin: process.execPath, argv: ["-e", probe, String(code)], timeoutSecs: 15 });
    assert.equal(result.exitCode, code);
    const { dir, permissions } = JSON.parse(result.stdoutShaInput);
    assert.notEqual(dir, tmpdir());
    if (process.platform !== "win32") assert.equal(permissions, 0);
    assert.equal(existsSync(dir), false);
    dirs.add(dir);
  }
  assert.equal(dirs.size, 2);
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
