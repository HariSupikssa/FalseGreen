// Test-only synchronization around the real, uninterrupted CLI. No Omega breakpoint,
// artificial tool result or cleanup handler. Only the parent decides when to kill.
import { once } from "node:events";
import { writeSync } from "node:fs";
import fs from "node:fs/promises";
import { syncBuiltinESMExports } from "node:module";
import { FileOmegaDurableTaskJournalStore } from "@future-agi/omega-core";
import { DiagnosticRun } from "../dist/recovery.js";

const [point] = process.argv.splice(2, 1);
async function barrier(label) {
  console.log(`READY ${label} ${process.pid}`);
  const release = once(process.stdin, "data");
  process.stdin.resume();
  await release;
  process.stdin.pause();
}

// Rendezvous before both contenders call resume, then hold the winner until
// the losing process has reported the result of its own acquisition attempt.
if (point === "race") await barrier("race");

const originalNote = DiagnosticRun.prototype.note;
DiagnosticRun.prototype.note = function (kind, status, fields) {
  const publication = kind === "checkpoint.saved" && fields.next[0] === "check";
  const prepared = kind === "checkpoint.prepared" && this.selected && !this.savedDiscovery;
  if (prepared) this.savedDiscovery = true;
  if (!(publication && point === "renamed")) originalNote.call(this, kind, status, fields);
  if ((publication && point === "renamed") || (prepared && point === "prepared")) {
    // Synchronous window: stop inside publication, before the trace append or rename.
    writeSync(1, `READY ${point} ${process.pid}\n`);
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 90000);
    throw new Error("Crash test parent did not terminate its worker");
  }
};

// Stop inside the SDK's real append, while its own directory lock is held.
if (point === "journal") {
  const append = fs.appendFile;
  fs.appendFile = async (path, data, options) => {
    if (String(path).endsWith("tool-journal.jsonl") && JSON.parse(data).status === "succeeded") {
      await barrier(point);
    }
    return append(path, data, options);
  };
  syncBuiltinESMExports();
}

const saveReceipt = FileOmegaDurableTaskJournalStore.prototype.save;
FileOmegaDurableTaskJournalStore.prototype.save = async function (record) {
  if (record.input.nodeId === "check") {
    if (point === "output" && record.status === "succeeded") await barrier(point);
    const saved = await saveReceipt.call(this, record);
    if (point === record.status) await barrier(point);
    return saved;
  }
  return saveReceipt.call(this, record);
};

const originalSave = DiagnosticRun.prototype.save;
DiagnosticRun.prototype.save = async function (cp, invocation) {
  await originalSave.call(this, cp, invocation);
  const target = point === "race" ? "check" : point;
  if (cp.phase === "after_superstep" && cp.completedNodeIds.at(-1) === target) await barrier(target);
};
await import("../dist/main.js");
