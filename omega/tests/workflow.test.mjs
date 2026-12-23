// Tests against REAL production functions in omega/src/workflow.ts.
import assert from "node:assert/strict";
import test from "node:test";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
  appendTrace,
  BATCH_SIZE,
  checkpointPath,
  crewWorkflow,
  dispatchTracePath,
  resumeCrew,
  runCrew,
  saveCheckpointAtomic,
} from "../src/workflow.ts";

test("paths and constants are run-scoped", () => {
  assert.equal(checkpointPath("r1"), "runs/r1/omega-checkpoint.json");
  assert.equal(dispatchTracePath("r1"), "runs/r1/dispatch.log");
  assert.equal(BATCH_SIZE, 10);
  assert.equal(crewWorkflow.workflow.nodes.length, 4);
});

test("run ids cannot escape runs/", () => {
  for (const bad of ["..", "../x", "a/b", "a\\b", "C:x", ""]) {
    assert.throws(() => checkpointPath(bad), /invalid run id/);
    assert.throws(() => dispatchTracePath(bad), /invalid run id/);
  }
});

test("saveCheckpointAtomic round-trips through a temp file", () => {
  const dir = mkdtempSync(join(tmpdir(), "fg-cp-"));
  const cp = { runId: "r", stepIndex: 1, batchCursor: 0, updatedAt: "t" };
  saveCheckpointAtomic(join(dir, "cp.json"), cp);
  assert.deepEqual(JSON.parse(readFileSync(join(dir, "cp.json"), "utf8")), cp);
});

test("appendTrace appends one JSON line per event", () => {
  const dir = mkdtempSync(join(tmpdir(), "fg-dt-"));
  const trace = join(dir, "dispatch.log");
  appendTrace(trace, { a: 1 });
  appendTrace(trace, { a: 2 });
  assert.equal(readFileSync(trace, "utf8").trim().split("\n").length, 2);
});

test("resumeCrew rejects a missing checkpoint", async () => {
  await assert.rejects(() => resumeCrew("no-such-run-ever"), /ENOENT/);
});

test("runCrew executes supervisor then triage with echo models", async (t) => {
  const dir = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const prev = process.cwd();
  process.chdir(dir);
  t.after(() => process.chdir(prev));
  const out = await runCrew("crew-t1", "lease batch one");
  assert.ok(out);
  const trace = readFileSync(join("runs", "crew-t1", "dispatch.log"), "utf8");
  assert.match(trace, /"nodeId":"supervisor-step"/);
  assert.match(trace, /"nodeId":"triage-step"/);
});
