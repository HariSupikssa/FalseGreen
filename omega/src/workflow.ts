/** Keyless Phase A diagnostic. Echo steps never select a provider or authorize work. */
import {
  agent, agentStep, decisionStep, defineWorkflow, inputStep, OmegaRuntime, outputStep,
  tool, ToolRegistry, toolStep, workflowEdge,
} from "@future-agi/omega-core";
import { AgentWorkflowRunner, type AgentWorkflowRunnerOptions } from "@future-agi/omega-core/workflow";
import { compileSample, DiagnosticError, discoverSample, sampleInputs, type SampleInputs } from "./tools.js";
import { DiagnosticRun } from "./recovery.js";

export { appendTrace, checkpointPath, dispatchTracePath, saveCheckpointAtomic } from "./recovery.js";
export const BATCH_SIZE = 10;

export const supervisor = agent({
  name: "FalseGreen Supervisor", model: "echo", tools: [],
  instructions:
    "You lease deterministic mutation work, enforce budgets, and hand survivors to triage. Never invent execution results.",
});

export const triage = agent({
  name: "FalseGreen Triage", model: "echo", tools: [],
  instructions:
    "You judge surviving mutants only from cited behavioural evidence. Unsupported claims become needs_human.",
});

export const crewWorkflow = defineWorkflow({
  id: "falsegreen-sample-diagnostic-v1", name: "FalseGreen diagnostic (echo, compile only)",
  steps: [
    inputStep("intake"),
    agentStep("supervisor-step", supervisor, { input: "Diagnostic: discover Sample Shop sites for {{input.runId}}." }),
    toolStep("discover", "fg_discover", { arguments: { run: "{{input.runId}}" } }),
    toolStep("check", "fg_check", { arguments: { record: "{{nodes.discover.content.record}}" } }),
    decisionStep("route", { inputFrom: "nodes.check.content" }),
    agentStep("triage-step", triage, { input: "Diagnostic only: {{nodes.check.content.mutationId}} compiled; no tests ran." }),
    outputStep("report-step", { inputFrom: "nodes.check.content" }),
    outputStep("hold", { input: { status: "unverified" } }),
  ],
  edges: [
    workflowEdge("intake", "supervisor-step"),
    workflowEdge("supervisor-step", "discover"),
    workflowEdge("discover", "check"),
    workflowEdge("check", "route"),
    workflowEdge("route", "triage-step", { kind: "branch", condition: { all: [
      { path: "output.compiled", equals: true }, { path: "output.testsExecuted", equals: 0 },
    ] } }),
    workflowEdge("route", "hold", { kind: "fallback" }),
    workflowEdge("triage-step", "report-step"),
  ],
});

type Breakpoints = AgentWorkflowRunnerOptions["breakpoints"];

function diagnosticRunner(run: DiagnosticRun, inputs: SampleInputs, breakpoints?: Breakpoints) {
  const tools = new ToolRegistry({ validateInput: true });
  tools.register(tool({
    name: "fg_discover", description: "Discover mutation sites in the fixed sample.",
    annotations: { idempotent: true }, inputSchema: { run: "string" },
    execute: (args) => {
      if (args.run !== run.id) throw new DiagnosticError("Mismatched discovery run");
      return run.engine("discover", () => discoverSample(inputs));
    },
  }));
  tools.register(tool({
    name: "fg_check", description: "Compile the exact selected mutation in memory without executing it.",
    annotations: { idempotent: true }, inputSchema: { record: "string" },
    execute: (args) => {
      const selected = run.selected;
      if (!selected || args.record !== selected.record) {
        throw new DiagnosticError("Mutation does not match discovery");
      }
      return run.engine("check", () => compileSample(inputs, selected));
    },
  }));
  const journal = { store: run.store, runId: run.id };
  return new AgentWorkflowRunner({
    runtime: new OmegaRuntime({ tools, journal }), journal, durability: "sync",
    agents: crewWorkflow.agents.map((a) => ("spec" in a ? a.spec : a)),
    breakpoints,
    onCheckpoint: (checkpoint, context) => run.save(checkpoint, context.workflowRunId),
    onEvent: (event) => run.event(event),
  });
}

async function execute(runId: string, request?: string, breakpoints?: Breakpoints) {
  const { workflow } = crewWorkflow;
  const run = new DiagnosticRun(runId, workflow.id, request === undefined ? "resume" : "start");
  try {
    const inputs = sampleInputs();
    const saved = run.mode === "resume" ? await run.restore(inputs) : undefined;
    const runner = diagnosticRunner(run, inputs, breakpoints);
    const result = saved
      ? await runner.resume(workflow, { input: saved.state.input }, { checkpoint: saved })
      : await runner.run(workflow, { input: { ...inputs, runId, diagnostic: true, request: request! } });
    const last = result.checkpoints.at(-1);
    if (!last || (result.status !== "succeeded" && result.status !== "waiting")) {
      throw new DiagnosticError(run.failure ?? `Omega diagnostic ${result.status}`);
    }
    await run.verifyReceipts(last);
    if (result.status === "succeeded" && (last.phase !== "finished" || !last.completedNodeIds.includes("report-step"))) {
      throw new DiagnosticError("Diagnostic held: no verified report");
    }
    if (result.status === "waiting" && (!breakpoints || last.phase !== "after_superstep" || !last.nextNodeIds.length)) {
      throw new DiagnosticError("Unexpected pause");
    }
    run.finish(result.status);
    return result;
  } catch (error) {
    const reason = error instanceof DiagnosticError ? error.message : "Diagnostic failed: check inputs and saved state";
    run.note("diagnostic.failed", "failed", { reason });
    throw new DiagnosticError(reason);
  } finally {
    run.close();
  }
}

export function runCrew(runId: string, input: string, breakpoints?: Breakpoints) {
  if (typeof input !== "string") throw new DiagnosticError("Missing diagnostic input");
  return execute(runId, input, breakpoints);
}

export function resumeCrew(runId: string) {
  return execute(runId);
}
