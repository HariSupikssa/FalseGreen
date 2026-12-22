// Manual demonstration: stop only a child we own. No assertions, resume or cleanup.
// Leave the run on disk for the judge to inspect and recover in another process.
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { inspectRun } from "../dist/recovery.js";
import { crewWorkflow } from "../dist/workflow.js";

const [id, ...extra] = process.argv.slice(2);
if (!id || extra.length) throw new Error("Usage: node omega/tests/pull-plug.mjs <new-run-id>");
process.chdir(fileURLToPath(new URL("../", import.meta.url)));
const child = spawn(process.execPath, ["tests/crash-worker.mjs", "discover", "diagnostic", id], {
  windowsHide: true, timeout: 120_000, killSignal: "SIGKILL", stdio: ["pipe", "pipe", "inherit"],
  env: { SystemRoot: process.env.SystemRoot, pythonLocation: process.env.pythonLocation },
});
const closed = once(child, "close");
const lines = createInterface({ input: child.stdout });
try {
  const { value } = await lines[Symbol.asyncIterator]().next();
  if (value !== `READY discover ${child.pid}`) throw new Error("Worker did not reach discovery; use a fresh ID");
  const { workflow } = crewWorkflow;
  const before = inspectRun(id, workflow.id, workflow.nodes.map(node => node.id));
  if (!before.active || before.currentStep !== "check") throw new Error("Not at the discovery checkpoint");
  const requestedAt = new Date().toISOString();
  if (!child.kill("SIGKILL")) throw new Error("Failed to terminate the diagnostic child");
  const [exitCode, signal] = await closed;
  console.log(JSON.stringify({ before, pid: child.pid, requestedAt, requestedSignal: "SIGKILL",
    exitedAt: new Date().toISOString(), exitCode, signal }, null, 2));
} finally {
  if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
  await closed;
}
