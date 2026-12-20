/**
 * FalseGreen Omega supervisor workflow helpers (M1).
 *
 * BLOCKED INTEGRATION: official @future-agi/omega-* 1.5.0 packages are
 * pinned in package.json but not installed/inspected in this environment
 * (Node >=22.18 + npm install pending user approval). No SDK calls are
 * invented here. What exists: per-run checkpoint persistence (atomic
 * temp+rename), a separate dispatch trace, and batch constants. Framework
 * registration/execution lands once the packages can be inspected.
 */
import { appendFileSync, renameSync, writeFileSync } from "node:fs";

export function checkpointPath(runId: string): string {
  return `runs/${runId}/checkpoint.json`;
}

export function dispatchTracePath(runId: string): string {
  return `runs/${runId}/dispatch.log`;
}

export interface Checkpoint {
  runId: string;
  stepIndex: number;
  batchCursor: number;
  updatedAt: string;
}

export function saveCheckpointAtomic(path: string, cp: Checkpoint): void {
  const tmp = `${path}.tmp`;
  writeFileSync(tmp, JSON.stringify(cp), "utf8");
  renameSync(tmp, path);
}

export function recordDispatch(trace: string, entry: object): void {
  appendFileSync(trace, `${JSON.stringify(entry)}\n`, "utf8");
}

export const BATCH_SIZE = 10;
export const STEPS = ["baseline", "mutate-batch"] as const;
export const OMEGA_INTEGRATION = "blocked: packages not installed/inspected" as const;
