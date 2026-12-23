/**
 * FalseGreen Omega crew (real SDK, keyless echo providers by default).
 *
 * Supervisor agent -> Triage agent, run by AgentWorkflowRunner from
 * @future-agi/omega-core 1.5.0. Checkpoints are persisted via onCheckpoint
 * (atomic temp+rename, per-run path); every step event is appended to a
 * separate dispatch trace so recovery can be audited independently.
 * Live Gemini replaces the echo model only when GEMINI_API_KEY + a
 * positive FG_GEMINI_RUN_CAP_MICROS are configured by the owner.
 */
import { appendFileSync, mkdirSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import {
  agent,
  agentStep,
  defineWorkflow,
  inputStep,
  outputStep,
} from "@future-agi/omega-core";
import { AgentWorkflowRunner } from "@future-agi/omega-core/workflow";

// runId comes from the command line: allow one plain directory name, never a path.
function runDir(runId: string): string {
  if (!/^[\w-]+$/.test(runId)) throw new Error(`invalid run id: ${JSON.stringify(runId)}`);
  return `runs/${runId}`;
}

export function checkpointPath(runId: string): string {
  return `${runDir(runId)}/omega-checkpoint.json`;
}

export function dispatchTracePath(runId: string): string {
  return `${runDir(runId)}/dispatch.log`;
}

export function saveCheckpointAtomic(cpPath: string, checkpoint: unknown): void {
  const tmp = `${cpPath}.tmp`;
  writeFileSync(tmp, JSON.stringify(checkpoint), "utf8");
  renameSync(tmp, cpPath);
}

export function appendTrace(tracePath: string, event: unknown): void {
  appendFileSync(tracePath, `${JSON.stringify(event)}\n`, "utf8");
}

export const supervisor = agent({
  name: "FalseGreen Supervisor",
  instructions:
    "You lease deterministic mutation work, enforce budgets, and hand survivors to triage. Never invent execution results.",
});

export const triage = agent({
  name: "FalseGreen Triage",
  instructions:
    "You judge surviving mutants only from cited behavioural evidence. Unsupported claims become needs_human.",
});

export const crewWorkflow = defineWorkflow({
  name: "FalseGreen Night Shift",
  steps: [
    inputStep("intake"),
    agentStep("supervisor-step", supervisor),
    agentStep("triage-step", triage),
    outputStep("report-step"),
  ],
});

export async function runCrew(
  runId: string,
  input: string,
  breakpoints?: { before?: readonly string[]; after?: readonly string[] },
): Promise<unknown> {
  const cpPath = checkpointPath(runId);
  const tracePath = dispatchTracePath(runId);
  mkdirSync(dirname(cpPath), { recursive: true });
  const runner = new AgentWorkflowRunner({
    agents: crewWorkflow.agents.map((a) => ("spec" in a ? a.spec : a)),
    ...(breakpoints ? { breakpoints } : {}),
    onCheckpoint: (checkpoint) => saveCheckpointAtomic(cpPath, checkpoint),
    onEvent: (event) =>
      appendTrace(tracePath, {
        ts: event.timestamp,
        kind: event.kind,
        nodeId: event.nodeId ?? null,
      }),
  });
  return runner.run(crewWorkflow.workflow, { input });
}

export async function resumeCrew(runId: string): Promise<unknown> {
  const { readFileSync } = await import("node:fs");
  const checkpoint = JSON.parse(readFileSync(checkpointPath(runId), "utf8"));
  const runner = new AgentWorkflowRunner({
    agents: crewWorkflow.agents.map((a) => ("spec" in a ? a.spec : a)),
    onEvent: (event) =>
      appendTrace(dispatchTracePath(runId), {
        ts: event.timestamp,
        kind: event.kind,
        nodeId: event.nodeId ?? null,
        via: "resume",
      }),
  });
  return runner.resume(crewWorkflow.workflow, { input: "resume" }, { checkpoint });
}

export const BATCH_SIZE = 10;
