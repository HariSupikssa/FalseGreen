/**
 * Tool adapters: engine CLI (JSON boundary), Tirion headless worker, Sonar.
 *
 * Tirion flags verified on tirion 0.5.0.983 (`tirion --help`); re-verify at
 * M0. No --allow-network: worker runs offline. Exit 143 = timeout.
 * Sonar: type/status model only — no scan is submitted or retrieved yet;
 * unscanned patches stay `unscanned`, never `passed`.
 */
import { spawn } from "node:child_process";
import { isAbsolute } from "node:path";

export const CLI_VERSION = "fg-cli/1";
export const ENGINE_COMMANDS = [
  "inspect", "baseline", "mutate", "run-mutant", "validate", "patch", "report",
  "sweep", "survivors", "verdict", "check-candidate", "record-gate",
] as const;

export interface EngineResult {
  cli_version: string;
  command: string;
  status: string;
  payload?: Record<string, unknown>;
}

export class BoundaryError extends Error {}

export function assertBoundary(obj: unknown): asserts obj is EngineResult {
  if (typeof obj !== "object" || obj === null) {
    throw new BoundaryError("engine result must be an object");
  }
  const o = obj as Record<string, unknown>;
  if (o.cli_version !== CLI_VERSION) {
    throw new BoundaryError(`CLI boundary mismatch: ${String(o.cli_version)}`);
  }
  if (typeof o.command !== "string" || !(ENGINE_COMMANDS as readonly string[]).includes(o.command)) {
    throw new BoundaryError(`unknown engine command: ${String(o.command)}`);
  }
  const STATUSES = ["ok", "blocked", "error"] as const;
  if (typeof o.status !== "string" || !(STATUSES as readonly string[]).includes(o.status)) {
    throw new BoundaryError(`unknown engine status: ${String(o.status)}`);
  }
  if (o.payload !== undefined &&
      (typeof o.payload !== "object" || o.payload === null || Array.isArray(o.payload))) {
    throw new BoundaryError("engine payload must be a plain object when present");
  }
}

export function tirionArgv(o: {
  worktree: string;
  taskFile: string;
  schemaFile: string;
  resultFile: string;
  sessionId: string;
  timeoutSecs: number;
  provider?: string;
  model?: string;
}): string[] {
  return [
    "-C", o.worktree,
    "--prompt", `@${o.taskFile}`,
    "--mode", "build",
    "--access", "workspace",
    "--shell-sandbox", "required",
    "--prompt-permission-mode", "fail-on-ask",
    "--format", "result-json",
    "--result-file", o.resultFile,
    "--output-schema", `@${o.schemaFile}`,
    "--output-schema-retries", "0",
    "--timeout", String(o.timeoutSecs),
    "--session-id", o.sessionId,
    ...(o.provider ? ["--build-provider-profile", o.provider] : []),
    ...(o.model ? ["--build-base-model", o.model, "--reasoning-effort", "low"] : []),
  ];
}

export interface TirionRunResult {
  exitCode: number | null;
  timedOut: boolean;
  stdoutShaInput: string;
  durationMs: number;
  blocked: boolean;
  blockReason?: string;
}

/**
 * Bounded Tirion subprocess. Never invoked against real providers here.
 * The caller must supply an ABSOLUTE binary path: this adapter never
 * reads PATH and never lets the OS resolve the binary through it.
 * A relative `bin` is refused without spawning anything.
 */
export function runTirion(opts: { bin: string; argv: string[]; timeoutSecs: number }): Promise<TirionRunResult> {
  const { bin, argv, timeoutSecs } = opts;
  const started = Date.now();
  const fail = (reason: string): Promise<TirionRunResult> =>
    Promise.resolve({
      exitCode: null, timedOut: false, stdoutShaInput: "",
      durationMs: Date.now() - started, blocked: true, blockReason: reason,
    });
  if (!isAbsolute(bin)) {
    return fail("refused: tirion binary path must be absolute, no PATH lookup");
  }
  return new Promise((resolve) => {
    const child = spawn(bin, argv, { shell: false, windowsHide: true });
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill();
    }, timeoutSecs * 1000);
    let out = "";
    child.stdout?.on("data", (d) => { out += String(d); });
    child.stderr?.on("data", () => { /* drained, never logged raw (may hold secrets) */ });
    child.on("error", (err) => {
      clearTimeout(timer);
      resolve({
        exitCode: null, timedOut, stdoutShaInput: out,
        durationMs: Date.now() - started, blocked: true,
        blockReason: `spawn failed: ${err.message}`,
      });
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      resolve({
        exitCode: code, timedOut: timedOut || code === 143,
        stdoutShaInput: out, durationMs: Date.now() - started,
        blocked: false,
      });
    });
  });
}

export type SonarState = "unscanned" | "pending" | "failed" | "passed";

export interface PatchScan {
  repo: string;
  commitSha: string;
  patchSha: string;
  state: SonarState;
  projectKey?: string;
  ceTaskId?: string;
  analysisId?: string;
}

/** Offline-honest Sonar adapter: no submission exists yet. */
export function unscannedScan(repo: string, commitSha: string, patchSha: string): PatchScan {
  return { repo, commitSha, patchSha, state: "unscanned" };
}
