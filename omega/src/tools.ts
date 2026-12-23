/**
 * Tool adapters: engine CLI (JSON boundary), Tirion headless worker, Sonar.
 *
 * Tirion flags verified on tirion 0.5.0.983 (`tirion --help`); re-verify at
 * M0. No --allow-network: worker runs offline. Exit 143 = timeout.
 * Sonar: type/status model only — no scan is submitted or retrieved yet;
 * unscanned patches stay `unscanned`, never `passed`.
 */
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { isAbsolute, join } from "node:path";
import { fileURLToPath } from "node:url";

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

// A separate, private protocol: compile checking is NOT fg-cli/1 run-mutant.
const protocol = "fg-omega/1";
const root = fileURLToPath(new URL("../../", import.meta.url));
const sample = "fixtures/sample_shop/shop.py";
const bootstrap = "import sys; sys.path.insert(0, 'engine'); from falsegreen.omega_bridge import main; sys.exit(main())";
export class DiagnosticError extends Error {}

export function sha256(bytes: string | Buffer): string {
  return createHash("sha256").update(bytes).digest("hex");
}

export function sampleInputs() {
  const digest = (path: string) => sha256(readFileSync(join(root, path)));
  const sourceSha = digest(sample);
  const specSha = digest("fixtures/sample_shop/spec.md");
  const code = ["engine/falsegreen/__init__.py", "engine/falsegreen/mutate.py",
    "engine/falsegreen/omega_bridge.py", "omega/package-lock.json",
    "omega/dist/main.js", "omega/dist/workflow.js", "omega/dist/tools.js", "omega/dist/recovery.js"];
  return { sourceSha, specSha, revision: sha256([sourceSha, specSha, ...code.map(digest)].join(":")) };
}

export type SampleInputs = ReturnType<typeof sampleInputs>;
export type Selection = { count: number; mutationId: string; record: string };
export type Compilation = { mutationId: string; compiled: true; testsExecuted: 0 };

function pythonExecutable(): string {
  const windows = process.platform === "win32";
  const local = join(root, ".venv", windows ? "Scripts/python.exe" : "bin/python");
  if (existsSync(local)) return local;
  // actions/setup-python provides an absolute install directory, not a shell command.
  const installation = process.env.pythonLocation;
  if (installation && isAbsolute(installation)) {
    return join(installation, windows ? "python.exe" : "bin/python3");
  }
  throw new DiagnosticError("Python 3.12 required: create the project .venv");
}

function sampleCall(operation: "discover" | "check", inputs: SampleInputs, record?: unknown) {
  const { sourceSha, specSha } = inputs;
  const result = spawnSync(pythonExecutable(), ["-I", "-B", "-S", "-X", "utf8", "-c", bootstrap, operation], {
    cwd: root, shell: false, windowsHide: true, encoding: "utf8", timeout: 30_000,
    maxBuffer: 1024 * 1024, killSignal: "SIGKILL",
    env: process.platform === "win32" ? { SystemRoot: process.env.SystemRoot } : {},
    input: JSON.stringify({ protocol, sourceSha, specSha, record }),
  });
  if (result.error || result.status !== 0) {
    const code = (result.error as NodeJS.ErrnoException | undefined)?.code;
    const reason = result.status === 3 ? "requires Python 3.12" : code ?? `exit ${result.status}`;
    throw new DiagnosticError(`Python ${operation} failed: ${reason}`);
  }
  let data;
  try {
    data = JSON.parse(result.stdout);
  } catch {
    throw new DiagnosticError("Malformed engine JSON");
  }
  if (data?.protocol !== protocol || data.operation !== operation || data.status !== "ok") {
    throw new DiagnosticError("Unexpected engine response");
  }
  return data;
}

export function discoverSample(inputs: SampleInputs): Selection {
  const { count, record } = sampleCall("discover", inputs);
  if (!Number.isSafeInteger(count) || count <= 0 || typeof record?.key !== "string" ||
      !/^[a-f0-9]{16}$/.test(record.key) || !/^[a-f0-9]{64}$/.test(record.source_digest) ||
      !["CMP", "ARITH", "CONST", "BOOL"].includes(record.operator) ||
      !/^\d+:\d+-\d+:\d+$/.test(record.span) || !Number.isSafeInteger(record.op_index) ||
      record.op_index < 0 || typeof record.replacement !== "string" || !record.replacement.includes("->")) {
    throw new DiagnosticError("Invalid mutation discovery response");
  }
  return { count, mutationId: record.key, record: JSON.stringify(record) };
}

export function compileSample(inputs: SampleInputs, selected: Selection): Compilation {
  const record = JSON.parse(selected.record);
  const data = sampleCall("check", inputs, record);
  if (data.compiled !== true || data.testsExecuted !== 0 || data.mutationId !== selected.mutationId ||
      data.mutationId !== record.key) {
    throw new DiagnosticError("Unverified compile result");
  }
  return { mutationId: data.mutationId, compiled: true, testsExecuted: 0 };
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
    "--allow-tool", "write_file",
    "--allow-tool", "apply_patch",
    "--max-output-tokens", "2048",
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

// mkdtemp creates an exclusive, owner-only directory. Never forward the
// parent's shared temp directory to a worker, even on Windows.
export function childTemp() {
  const parent = tmpdir();
  if (!isAbsolute(parent)) throw new DiagnosticError("Absolute temporary directory required");
  const dir = mkdtempSync(join(parent, "fg-child-"));
  return {
    env: { TMPDIR: dir, TMP: dir, TEMP: dir },
    cleanup: () => rmSync(dir, { recursive: true, force: true, maxRetries: 3 }),
  };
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
export function runTirion(opts: { bin: string; argv: string[]; timeoutSecs: number; cwd?: string }): Promise<TirionRunResult> {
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
  const temp = childTemp();
  return new Promise<TirionRunResult>((resolve) => {
    const child = spawn(bin, argv, { shell: false, windowsHide: true, cwd: opts.cwd,
      stdio: ["ignore", opts.cwd ? "ignore" : "pipe", "pipe"],
      env: { SystemRoot: process.env.SystemRoot, HOME: process.env.HOME, USERPROFILE: process.env.USERPROFILE,
        LOCALAPPDATA: process.env.LOCALAPPDATA, APPDATA: process.env.APPDATA, ...temp.env },
    });
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGKILL");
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
  }).finally(temp.cleanup);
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
