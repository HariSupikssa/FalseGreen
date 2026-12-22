import { fileURLToPath } from "node:url";
import { crewWorkflow, resumeCrew, runCrew } from "./workflow.js";
import { DiagnosticError } from "./tools.js";
import { checkpointPath, inspectRun, selectionAt } from "./recovery.js";

async function main() {
  const [mode, runId, ...extra] = process.argv.slice(2);
  if (!runId || extra.length || !["start", "run-paused", "diagnostic", "resume", "status", "history"].includes(mode)) {
    throw new DiagnosticError("Usage: workflow -- diagnostic|start|run-paused|resume|status|history <run-id> (diagnostic only)");
  }
  // npm --prefix and a direct node invocation must resolve the same private run.
  process.chdir(fileURLToPath(new URL("../", import.meta.url)));
  const { workflow } = crewWorkflow;
  const snapshot = () => inspectRun(runId, workflow.id, workflow.nodes.map(n => n.id));
  if (mode === "status" || mode === "history") {
    const info = snapshot();
    const { workflowId, status, mutationId, recoveries } = info;
    const summary = mode === "status" ? info : { runId, workflowId, status, mutationId, recoveries };
    console.log(JSON.stringify(summary, null, 2));
    return;
  }
  const pause = mode === "start" || mode === "run-paused";
  const result = mode === "resume" ? await resumeCrew(runId)
    : await runCrew(runId, "Compile one Sample Shop mutation", pause ? { after: ["discover"] } : undefined);
  const last = result.checkpoints.at(-1)!;
  const selected = selectionAt(last);
  if (!selected || result.status !== (pause ? "waiting" : "succeeded") ||
      (pause && last.nextNodeIds[0] !== "check")) {
    throw new DiagnosticError("Unexpected diagnostic frontier");
  }
  console.log(JSON.stringify({
    diagnostic: true, runId, workflowId: result.workflowId, workflowRunId: result.id,
    status: result.status, count: selected.count, mutationId: selected.mutationId,
    compiled: last.completedNodeIds.includes("check"), testsExecuted: 0,
    checkpoint: checkpointPath(runId), checkpointId: last.id, next: last.nextNodeIds,
    lastCompletedStep: last.completedNodeIds.at(-1), recovery: mode === "resume" ? snapshot().recoveries.at(-1) : undefined,
  }));
}

main().catch((error) => {
  const reason = error instanceof DiagnosticError ? error.message : "Diagnostic unavailable";
  console.error(JSON.stringify({ diagnostic: true, status: "failed", reason }));
  process.exitCode = 1;
});
