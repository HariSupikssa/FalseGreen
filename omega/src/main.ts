import { loadConfig, realDeps, realWatchIO, runShift } from "./crew.ts";
import { resumeCrew, runCrew } from "./workflow.ts";

if (process.argv[2] === "night") {
  // Unattended entry point: safe to kill at any moment and run again; the ledger remembers.
  const cfg = loadConfig();
  await runShift(cfg, realDeps(cfg), realWatchIO(cfg));
} else if (process.argv[2] === "run-paused") {
  const out = await runCrew(process.argv[3], "Lease batch, pause after supervisor.", {
    after: ["supervisor-step"],
  });
  console.log(JSON.stringify({ status: "paused-at-checkpoint", output: out }, null, 2));
} else if (process.argv[2] === "resume") {
  const out = await resumeCrew(process.argv[3]);
  console.log(JSON.stringify({ status: "resumed", output: out }, null, 2));
} else {
  const runId = process.argv[2] ?? `omega-${Date.now()}`;
  const input = process.argv[3] ?? "Lease the first mutation batch for the pinned sample.";
  const out = await runCrew(runId, input);
  console.log(JSON.stringify({ runId, status: "completed", output: out }, null, 2));
}
