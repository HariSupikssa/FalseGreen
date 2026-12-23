// Tests against REAL production functions in omega/src/workflow.ts.
import assert from "node:assert/strict";
import test from "node:test";
import { spawnSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { cpSync, existsSync, linkSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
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
} from "../dist/workflow.js";

const omega = fileURLToPath(new URL("../", import.meta.url));
const readJson = (path) => JSON.parse(readFileSync(path, "utf8"));
const traceRows = (dir) => readFileSync(join(dir, "dispatch.log"), "utf8").trim().split("\n").map(JSON.parse);

const venv = join(omega, "..", ".venv");
const pythonLocation = existsSync(venv) ? (process.platform === "win32" ? join(venv, "Scripts") : venv)
  : process.env.pythonLocation;

function invoke(app, command, id, expected = 0) {
  const child = spawnSync(process.execPath, [join(app, "dist/main.js"), command, id], {
    encoding: "utf8", timeout: 90000, shell: false, windowsHide: true,
    env: { SystemRoot: process.env.SystemRoot, NODE_V8_COVERAGE: process.env.NODE_V8_COVERAGE,
      pythonLocation },
  });
  assert.equal(child.status, expected, child.error?.message ?? `${child.stdout} ${child.stderr}`);
  // Node 22 may also emit an experimental node:sqlite warning on stderr.
  return JSON.parse(expected === 0 ? child.stdout : child.stderr.split("\n").find(line => line.startsWith("{")));
}

function privateRun(t) {
  const id = `test-${randomUUID()}`;
  const dir = join(omega, "runs", id);
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return { id, dir, path: join(dir, "omega-checkpoint.json") };
}

test("paths and constants are run-scoped", () => {
  assert.equal(checkpointPath("r1"), "runs/r1/omega-checkpoint.json");
  assert.equal(dispatchTracePath("r1"), "runs/r1/dispatch.log");
  assert.equal(BATCH_SIZE, 10);
  assert.deepEqual(crewWorkflow.workflow.nodes.map(n => n.kind),
    ["input", "agent", "tool", "tool", "decision", "agent", "output", "output"]);
  assert.ok(crewWorkflow.workflow.edges.some(edge => edge.kind === "fallback" && edge.target === "hold"));
});

test("run ids cannot escape runs/", () => {
  for (const bad of ["..", "../x", "a/b", "a\\b", "C:x", ""]) {
    assert.throws(() => checkpointPath(bad), /Invalid run ID/);
    assert.throws(() => dispatchTracePath(bad), /Invalid run ID/);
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
  assert.equal(out.status, "succeeded");
  assert.equal(out.output.compiled, true);
  assert.equal(out.output.testsExecuted, 0);
  const trace = readFileSync(join("runs", "crew-t1", "dispatch.log"), "utf8");
  assert.match(trace, /"nodeId":"supervisor-step"/);
  assert.match(trace, /"nodeId":"triage-step"/);
});

test("fresh processes discover 15 sites once, resume the exact record, and refuse replay", (t) => {
  const { id, dir, path } = privateRun(t);
  const first = invoke(omega, "start", id);
  assert.equal(first.status, "waiting");
  assert.equal(first.diagnostic, true);
  assert.equal(first.count, 15);
  assert.equal(first.compiled, false);
  const paused = readJson(path);
  assert.equal(paused.phase, "after_superstep");
  assert.deepEqual(paused.nextNodeIds, ["check"]);
  assert.equal(paused.state.input.runId, id);
  const selection = paused.state.nodes.discover.content;
  assert.equal(JSON.parse(selection.record).key, first.mutationId);
  assert.match(invoke(omega, "start", id, 1).reason, /already used/);

  const resumed = invoke(omega, "resume", id);
  assert.notEqual(resumed.workflowRunId, first.workflowRunId);
  assert.equal(resumed.mutationId, first.mutationId);
  assert.equal(resumed.status, "succeeded");
  assert.equal(resumed.compiled, true);
  assert.equal(resumed.testsExecuted, 0);
  const final = readJson(path);
  assert.equal(final.phase, "finished");
  assert.deepEqual(final.state.input, paused.state.input);
  assert.deepEqual(final.nextNodeIds, []);
  assert.deepEqual(final.state.nodes.discover.content, selection);
  assert.equal(final.state.nodes.check.content.mutationId, first.mutationId);
  assert.match(invoke(omega, "resume", id, 1).reason, /already completed/);
  assert.deepEqual(readJson(path), final);
  const rows = traceRows(dir);
  const events = kind => rows.filter(r => r.kind === kind);
  assert.deepEqual(events("workflow.step.finished").map(r => r.nodeId),
    ["intake", "supervisor-step", "discover", "check", "route", "triage-step", "report-step"]);
  assert.deepEqual(events("checkpoint.saved").map(r => r.superstep), [0, 1, 2, 3, 4, 5, 6, 6]);
  assert.equal(events("checkpoint.saved").at(-1).status, "finished");
  assert.equal(events("recovery.started").length, 1);
  assert.deepEqual(events("engine.discovered").map(r => r.mutationId), [first.mutationId]);
  assert.deepEqual(events("engine.compiled").map(r => r.mutationId), [first.mutationId]);
  assert.ok(rows.every(r => r.runId === id && r.workflowId === first.workflowId && r.diagnostic &&
    r.worker && r.status && r.durationMs >= 0 && Number.isFinite(Date.parse(r.ts))));
  assert.equal(events("diagnostic.failed").at(-1).reason, "Run already completed");
  assert.ok(existsSync(join(dir, "tool-journal.jsonl")));
  saveCheckpointAtomic(path, paused);
  assert.match(invoke(omega, "resume", id, 1).reason, /Stale/);
});

test("reject unsafe IDs, missing arguments, unsupported modes and linked lock artifacts", (t) => {
  for (const id of ["", "../escape", "a/b", "a\\b", "foo:bar", "NUL", "COM1", "x".repeat(49)]) {
    assert.throws(() => checkpointPath(id), /Invalid run ID/);
  }
  assert.match(invoke(omega, "live", "disabled", 1).reason, /diagnostic only/);
  assert.match(invoke(omega, "start", "../escape", 1).reason, /Invalid run ID/);
  const { id, dir } = privateRun(t);
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, "active.lock"), "occupied");
  try {
    linkSync(join(dir, "active.lock"), join(dir, "alias"));
  } catch (error) {
    // Some Windows policies forbid creating a hard link even within a private test directory.
    if (error.code !== "EPERM") throw error;
    mkdirSync(join(dir, "writer.sqlite")); // still exercise refusal of non-regular lock files
  }
  assert.match(invoke(omega, "resume", id, 1).reason, /Unsafe run artifact/);
  assert.equal(readFileSync(join(dir, "active.lock"), "utf8"), "occupied");
  assert.equal(existsSync(join(dir, "dispatch.log")), false);
});

test("refuse changed source, spec, checkpoint and missing journal without calling Python again", (t) => {
  // Use an independent sample checkout nested under omega so SDK imports resolve normally.
  const { dir } = privateRun(t);
  const app = join(dir, "omega");
  const files = ["omega/dist", "omega/package.json", "omega/package-lock.json", "fixtures/sample_shop/shop.py",
    "fixtures/sample_shop/spec.md", "engine/falsegreen/__init__.py", "engine/falsegreen/mutate.py",
    "engine/falsegreen/omega_bridge.py"];
  for (const file of files) cpSync(join(omega, "..", file), join(dir, file), { recursive: true });
  const id = "changed";
  const savedDir = join(app, "runs", id);
  const path = join(savedDir, "omega-checkpoint.json");
  invoke(app, "run-paused", id);
  const paused = readFileSync(path);
  for (const file of ["fixtures/sample_shop/shop.py", "fixtures/sample_shop/spec.md", "engine/falsegreen/mutate.py"]) {
    writeFileSync(join(dir, file), "changed");
    assert.match(invoke(app, "resume", id, 1).reason, /Changed input/);
    cpSync(join(omega, "..", file), join(dir, file));
  }
  writeFileSync(path, "{");
  assert.match(invoke(app, "resume", id, 1).reason, /Malformed checkpoint/);
  const changed = JSON.parse(paused);
  changed.state.input.runId = "other";
  saveCheckpointAtomic(path, changed);
  assert.match(invoke(app, "resume", id, 1).reason, /mismatched checkpoint/);
  writeFileSync(path, paused);
  rmSync(join(savedDir, "tool-journal.jsonl"));
  assert.match(invoke(app, "resume", id, 1).reason, /journal receipt/);
  assert.deepEqual(traceRows(savedDir).filter(r => r.kind.startsWith("engine.")).map(r => r.kind),
    ["engine.discovered"]);

  writeFileSync(join(dir, "fixtures/sample_shop/shop.py"), "def invalid(: # sensitive text");
  const failed = invoke(app, "start", "broken", 1);
  assert.match(failed.reason, /Python discover failed/);
  const failures = traceRows(join(app, "runs", "broken"));
  assert.ok(failures.some(r => r.kind === "engine.failed" && r.reason === failed.reason));
  assert.doesNotMatch(JSON.stringify(failures), /sensitive text/);
  assert.ok(!failures.some(r => r.nodeId === "triage-step"));
});
