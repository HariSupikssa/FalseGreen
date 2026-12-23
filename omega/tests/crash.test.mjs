import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { appendFileSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const json = path => JSON.parse(readFileSync(path, "utf8"));
const lines = path => readFileSync(path, "utf8").trim().split("\n").map(JSON.parse);

function isolated(t) {
  const id = `crash-${randomUUID()}`;
  const dir = join(root, "runs", id);
  const children = new Set();
  t.after(async () => {
    for (const { child, done } of children) {
      if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
      await done;
    }
    rmSync(dir, { recursive: true, force: true });
  });
  function launch(mode, point) {
    const args = point ? ["tests/crash-worker.mjs", point] : ["dist/main.js"];
    const child = spawn(process.execPath, [...args, mode, id], {
      cwd: root, shell: false, windowsHide: true, timeout: 90000, killSignal: "SIGKILL",
      env: { SystemRoot: process.env.SystemRoot, pythonLocation: process.env.pythonLocation,
        NODE_V8_COVERAGE: process.env.NODE_V8_COVERAGE },
    });
    let out = "", err = "", signalReady, signalWinner;
    const won = new Promise(resolve => { signalWinner = resolve; });
    const ready = new Promise(resolve => { signalReady = resolve; });
    child.stdout.on("data", chunk => {
      out += chunk;
      if (out.includes(`READY ${point} ${child.pid}`)) signalReady(true);
      if (out.includes(`READY check ${child.pid}`)) signalWinner(true);
    });
    child.stderr.on("data", chunk => { err += chunk; });
    const done = new Promise((resolve, reject) => {
      child.once("error", reject);
      child.once("close", (code, signal) => resolve({ code, signal, out, err }));
    });
    const worker = {
      child, done, won,
      release() { child.stdin.write("continue\n"); },
      async barrier() {
        const state = await Promise.race([ready, done]);
        assert.equal(state, true, `worker exited before ${point}: ${JSON.stringify(state)}`);
        assert.equal(child.exitCode, null);
      },
      async kill() {
        assert.ok(child.kill("SIGKILL"));
        const result = await done;
        assert.ok(result.signal === "SIGKILL" || (process.platform === "win32" && result.code === 1));
        return result;
      },
      async result(expected = 0) {
        const result = await done;
        assert.equal(result.code, expected, result.err || result.out);
        const text = expected ? result.err.trim().split("\n").find(line => line.startsWith("{"))
          : result.out.replace(/^READY .*\r?\n/gm, "");
        assert.ok(text?.trim(), `missing CLI result: ${result.out} ${result.err}`);
        return JSON.parse(text);
      },
    };
    children.add(worker);
    return worker;
  }
  return { id, dir, launch, checkpoint: () => json(join(dir, "omega-checkpoint.json")),
    trace: () => lines(join(dir, "dispatch.log")), journal: () => lines(join(dir, "tool-journal.jsonl")) };
}

test("SIGKILL after durable discovery: fresh resume skips the completed tool and refuses replay", async t => {
  const run = isolated(t);
  const original = run.launch("diagnostic", "discover");
  await original.barrier();
  const cp = run.checkpoint();
  assert.deepEqual(cp.nextNodeIds, ["check"]);
  const { count, mutationId } = cp.state.nodes.discover.content;
  assert.equal(count, 15);
  const exit = await original.kill();
  t.diagnostic(`${original.child.pid} exited ${exit.signal ?? exit.code}; ${cp.id} next=check mutation=${mutationId}`);
  const resumed = await run.launch("resume").result();
  assert.equal(resumed.status, "succeeded");
  assert.equal(resumed.mutationId, mutationId);
  assert.equal(resumed.compiled, true);
  assert.equal(resumed.testsExecuted, 0);
  assert.match((await run.launch("resume").result(1)).reason, /already completed/);
  assert.deepEqual(run.trace().filter(r => r.kind.startsWith("engine.")).map(r => [r.kind, r.mutationId]),
    [["engine.discovered", mutationId], ["engine.compiled", mutationId]]);
  assert.deepEqual(run.journal().filter(r => r.status === "succeeded").map(r => r.input.nodeId), ["discover", "check"]);
  assert.deepEqual(resumed.recovery.skipped, cp.completedNodeIds);
  assert.ok(resumed.recovery.durationMs >= 0);
});

async function crash(run, point, mode = "diagnostic") {
  const worker = run.launch(mode, point);
  await worker.barrier();
  await worker.kill();
}

test("live owner remains exclusive, can be inspected and continues after refusal", async t => {
  const run = isolated(t);
  const owner = run.launch("diagnostic", "discover");
  await owner.barrier();
  const before = run.trace();
  const [refused, status] = await Promise.all([run.launch("resume").result(1), run.launch("status").result()]);
  assert.match(refused.reason, /locked/);
  assert.equal(status.active, true);
  assert.equal(status.status, "running");
  assert.equal(status.currentStep, "check");
  assert.deepEqual(run.trace(), before);
  owner.release();
  assert.equal((await owner.result()).status, "succeeded");
  assert.equal(run.trace().filter(row => row.kind === "recovery.started").length, 0);
});

test("two competing resumes after a kill admit one writer only", async t => {
  const run = isolated(t);
  await crash(run, "discover");
  const contenders = [run.launch("resume", "race"), run.launch("resume", "race")];
  await Promise.all(contenders.map(w => w.barrier()));
  for (const worker of contenders) worker.release();
  const [one, two] = await Promise.all(contenders.map(w => Promise.race([w.won, w.done])));
  const winner = one === true ? 0 : 1;
  assert.equal([one, two].filter(result => result === true).length, 1);
  assert.match((await contenders[1 - winner].result(1)).reason, /locked/);
  contenders[winner].release();
  assert.equal((await contenders[winner].result()).status, "succeeded");
  assert.equal(run.trace().filter(row => row.kind === "recovery.started").length, 1);
});

test("two kills on different rounds preserve all completed work and history", async t => {
  const run = isolated(t);
  await crash(run, "discover");
  await crash(run, "triage-step", "resume");
  const cp = run.checkpoint();
  assert.deepEqual(cp.nextNodeIds, ["report-step"]);
  assert.equal((await run.launch("resume").result()).status, "succeeded");
  const history = await run.launch("history").result();
  assert.deepEqual(history.recoveries.map(r => r.status), ["interrupted", "succeeded"]);
  assert.deepEqual(history.recoveries[1].skipped, cp.completedNodeIds);
  assert.deepEqual(run.trace().filter(r => r.kind === "workflow.step.finished").map(r => r.nodeId),
    [...cp.completedNodeIds, "report-step"]);
});

for (const point of ["prepared", "renamed", "started", "output", "succeeded", "journal"]) {
  test(`kill at ${point}: recover torn appends without repeating a durable operation`, async t => {
    const run = isolated(t);
    await crash(run, point);
    appendFileSync(join(run.dir, "dispatch.log"), '{"ts":"interrup');
    appendFileSync(join(run.dir, "tool-journal.jsonl"), '{"protocol":');
    const resumed = await run.launch("resume").result();
    assert.equal(resumed.status, "succeeded");
    const rows = run.trace();
    assert.ok(rows.some(r => r.kind === "trace.tail-truncated"));
    assert.ok(rows.some(r => r.kind === "journal.tail-truncated"));
    if (["prepared", "renamed"].includes(point)) assert.ok(rows.some(r => r.kind === "checkpoint.saved" && r.recovered));
    if (point === "started") assert.ok(rows.some(r => r.kind === "recovery.retry"));
    if (point === "journal") assert.ok(rows.some(r => r.kind === "journal.owner-preserved"));
    if (["output", "succeeded", "journal"].includes(point)) assert.ok(rows.some(r => r.kind === "recovery.replay"));
    assert.deepEqual(rows.filter(r => r.kind.startsWith("engine.")).map(r => r.kind), ["engine.discovered", "engine.compiled"]);
    assert.deepEqual(run.journal().map(r => r.status), ["started", "succeeded", "started", "succeeded"]);
  });
}

test("refuse inconsistent receipts and corrupt complete trace rows, never delete a legacy marker", async t => {
  const run = isolated(t);
  await crash(run, "discover");
  const marker = join(run.dir, "active.lock");
  writeFileSync(marker, String(process.pid));
  const journal = join(run.dir, "tool-journal.jsonl");
  const receipts = run.journal();
  writeFileSync(journal, JSON.stringify(receipts[1]) + "\n");
  assert.match((await run.launch("resume").result(1)).reason, /journal receipt/);
  receipts[1].result.count++;
  writeFileSync(journal, receipts.map(r => JSON.stringify(r)).join("\n") + "\n");
  assert.match((await run.launch("resume").result(1)).reason, /journal receipt/);
  assert.equal(readFileSync(marker, "utf8"), String(process.pid));
  const trace = join(run.dir, "dispatch.log");
  appendFileSync(trace, "{broken}\n");
  const before = readFileSync(trace);
  assert.match((await run.launch("resume").result(1)).reason, /Corrupt dispatch trace/);
  assert.deepEqual(readFileSync(trace), before);
});
