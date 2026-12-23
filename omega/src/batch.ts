/** Phase B: one real Omega tool step per independently receipted pytest job. */
import { spawnSync } from "node:child_process";
import { existsSync, lstatSync, mkdirSync, readFileSync, realpathSync } from "node:fs";
import { join, resolve, isAbsolute } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";
import { agent, agentStep, defineWorkflow, inputStep, OmegaRuntime, outputStep,
  tool, toolStep, ToolRegistry, workflowEdge } from "@future-agi/omega-core";
import { AgentWorkflowRunner, type AgentWorkflowCheckpoint } from "@future-agi/omega-core/workflow";
import { appendTrace, saveCheckpointAtomic } from "./recovery.js";
import { childTemp, DiagnosticError, sha256 } from "./tools.js";

const root = fileURLToPath(new URL("../../", import.meta.url));
export type Summary = { run: string; target: string; pin: string; jobs: string[]; completed: string[];
  status: string; counts: Record<string, number>; attempts: number };
export type Engine = <T>(action: string, args?: Record<string, unknown>) => T;
export type Event = Record<string, unknown>;

export function engine(run: string): Engine {
  const win = process.platform === "win32";
  const venv = join(root, ".venv", win ? "Scripts/python.exe" : "bin/python");
  const location = process.env.pythonLocation;
  const python = existsSync(venv) ? venv : location && isAbsolute(location) &&
    join(location, win ? "python.exe" : "bin/python3");
  if (!python) throw new DiagnosticError("Project Python 3.12 required");
  return (action, args = {}) => {
    const temp = childTemp();
    let child;
    try {
      child = spawnSync(python, ["-I", "-B", "-S", "-X", "utf8", "-c",
        "import sys; sys.path.insert(0,'engine'); from falsegreen.batch import main; sys.exit(main())"], {
        cwd: root, windowsHide: true, shell: false, encoding: "utf8", timeout: 480_000, killSignal: "SIGKILL",
        input: JSON.stringify({ ...args, action, run }), maxBuffer: 2_000_000,
        env: { PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, USERPROFILE: process.env.USERPROFILE,
          HOME: process.env.HOME, LOCALAPPDATA: process.env.LOCALAPPDATA, ...temp.env },
      });
    } finally {
      temp.cleanup();
    }
    if (child.error || !child.stdout) throw new DiagnosticError("Engine process unavailable or timed out");
    const reply = JSON.parse(child.stdout);
    if (child.status !== 0 || reply.ok !== true) throw new DiagnosticError(reply.reason ?? "Engine refused request");
    return reply.body;
  };
}

export function runPath(id: string, start = false) {
  if (!/^b-[a-z0-9-]{1,40}$/.test(id)) throw new DiagnosticError("Invalid batch ID");
  const dir = resolve(root, "runs", id);
  if (!lstatSync(resolve(root, "runs")).isDirectory()) throw new DiagnosticError("Unsafe runs root");
  if (start) mkdirSync(dir, { mode: 0o700 });
  if (realpathSync(dir) !== dir || !lstatSync(dir).isDirectory()) throw new DiagnosticError("Unsafe batch directory");
  for (const file of ["writer.sqlite", "dispatch.log", "omega-checkpoint.json", "review.json"]) {
    const stat = lstatSync(join(dir, file), { throwIfNoEntry: false });
    if (stat && (!stat.isFile() || stat.nlink !== 1)) throw new DiagnosticError("Unsafe batch file");
  }
  return dir;
}

export async function exclusive<T>(dir: string, work: () => Promise<T>): Promise<T> {
  for (const suffix of ["-wal", "-shm", "-journal"]) {
    if (lstatSync(join(dir, `writer.sqlite${suffix}`), { throwIfNoEntry: false })) {
      throw new DiagnosticError("Unexpected writer sidecar");
    }
  }
  const lock = new DatabaseSync(join(dir, "writer.sqlite"));
  try {
    try { lock.exec("PRAGMA busy_timeout=0; PRAGMA journal_mode=MEMORY; BEGIN IMMEDIATE"); }
    catch { throw new DiagnosticError("Batch already active or lock unavailable"); }
    return await work();
  } finally { lock.close(); }
}

function graph(jobs: string[]) {
  const supervisor = agent({ name: "Mutation supervisor", model: "echo", tools: [],
    instructions: "Dispatch the pinned batch in order. Execution receipts are authoritative." });
  const triage = agent({ name: "Survivor intake", model: "echo", tools: [],
    instructions: "Receive survivors for evidence review. No behavioural verdict or authoring in Phase B." });
  const steps = [inputStep("input"), agentStep("supervise", supervisor, { input: "Batch {{input.run}}" }),
    ...jobs.map((task, i) => toolStep(`job${i}`, "fg_execute", { arguments: { task } })),
    toolStep("survivors", "fg_survivors", { arguments: {} }),
    agentStep("triage", triage, { input: "Unverified survivor handoff: {{nodes.survivors.content.records}}" }),
    outputStep("report", { inputFrom: "nodes.survivors.content" })];
  return defineWorkflow({ id: "falsegreen-batch-v1", name: "FalseGreen mutation execution", steps,
    edges: steps.slice(1).map((node, i) => workflowEdge(steps[i].node.id, node.node.id)) });
}

export function loadCheckpoint(path: string, info: Summary) {
  if (!existsSync(path)) return undefined;
  const { cp, digest } = JSON.parse(readFileSync(path, "utf8")) as {cp: AgentWorkflowCheckpoint; digest: string};
  const input = cp.state.input as Record<string, unknown>;
  if (digest !== sha256(JSON.stringify(cp)) || input.run !== info.run || input.pin !== info.pin ||
      input.plan !== sha256(JSON.stringify(info.jobs)) || info.jobs.some((key, i) =>
        cp.completedNodeIds.includes(`job${i}`) && !info.completed.includes(key))) {
    throw new DiagnosticError("Checkpoint and ledger disagree");
  }
  return cp;
}

export async function executeBatch(dir: string, call: Engine, info: Summary,
  active?: (event: Event) => Promise<void>) {
  const { run, jobs } = info;
  const log = (kind: string, fields: Event) => {
    const event = { at: new Date().toISOString(), pid: process.pid, run, kind, ...fields };
    appendTrace(join(dir, "dispatch.log"), event);
    console.log(JSON.stringify(event));
    return event;
  };
  const path = join(dir, "omega-checkpoint.json");
  const saved = loadCheckpoint(path, info);
  log(saved ? "resume" : "begin", { skipped: info.completed, checkpoint: saved?.id });
  if (saved?.completedNodeIds.includes("report")) return call<Summary>("complete");
  const crew = graph(jobs);
  const tools = new ToolRegistry({ validateInput: true });
  let failure: unknown;
  tools.register(tool({ name: "fg_execute", description: "Collect or run one isolated, pinned pytest job",
    inputSchema: { task: "string" }, annotations: { idempotent: true },
    execute: async ({ task }) => {
      try {
        if (typeof task !== "string" || !jobs.includes(task)) throw new DiagnosticError("Unknown task");
        const launch = call<Event>("launch", { task });
        let result = launch;
        if (!launch.outcome) {
          const event = log("container", { task, ...launch });
          if (active && launch.state === "running" && jobs.indexOf(task) >= 6) await active(event);
          result = call<Event>("finish", { task });
        }
        const { outcome, attempt, elapsedMs, passed, collected, reused } = result;
        log("result", { task, outcome, attempt, elapsedMs, passed, collected, reused });
        if (jobs.indexOf(task) < 3 && outcome !== (task === "collect" ? "COLLECTED" : "PASSED")) {
          throw new DiagnosticError("Collection or clean baseline failed; inspect report");
        }
        return { task, outcome: String(outcome), attempt: Number(attempt) };
      } catch (error) { failure = error; throw error; }
    } }));
  tools.register(tool({ name: "fg_survivors", description: "Export ledger-backed survivor evidence",
    inputSchema: {}, annotations: { idempotent: true }, execute: () => {
      const records = call<unknown[]>("handoff");
      log("survivor.handoff", { count: records.length, agent: "Survivor intake", model: "echo" });
      return { records: JSON.stringify(records) };
    } }));
  // The transactional Python ledger is the idempotency store for this graph.
  const runner = new AgentWorkflowRunner({ runtime: new OmegaRuntime({ tools }), journal: false,
    agents: crew.agents.map(a => "spec" in a ? a.spec : a), durability: "sync", maxSupersteps: jobs.length + 10,
    onCheckpoint: cp => {
      if (cp.phase === "after_superstep" || cp.phase === "finished") {
        saveCheckpointAtomic(path, { cp, digest: sha256(JSON.stringify(cp)) });
      }
    } });
  const input = { run, pin: info.pin, plan: sha256(JSON.stringify(jobs)) };
  const result = saved ? await runner.resume(crew.workflow, { input }, { checkpoint: saved })
    : await runner.run(crew.workflow, { input });
  if (failure) throw failure;
  if (result.status !== "succeeded") throw new DiagnosticError(`Omega batch ${result.status}`);
  log("workflow.completed", { workflowRunId: result.id });
  return call<Summary>("complete");
}

export async function command(mode: string, run: string, target?: string, active?: (event: Event) => Promise<void>) {
  if (!["run", "resume", "report", "status"].includes(mode) ||
      (mode === "run" ? !["sample", "humanize"].includes(target ?? "") : !!target)) {
    throw new DiagnosticError("Usage: run b-<id> sample|humanize or resume|status|report b-<id>");
  }
  const dir = runPath(run, mode === "run");
  const call = engine(run);
  if (mode === "status") {
    const info = call<Summary>(mode);
    if (info.status !== "RUNNING") return info;
    try { return await exclusive(dir, async () => ({ ...info, status: "INTERRUPTED" })); }
    catch (error) {
      if (error instanceof DiagnosticError && error.message.startsWith("Batch already active")) return info;
      throw error;
    }
  }
  return exclusive(dir, async () => {
    if (mode === "report") return call<Summary>(mode);
    const info = call<Summary>(mode === "run" ? "init" : "resume", { target });
    try { return await executeBatch(dir, call, info, active); }
    catch (error) { call("report"); throw error; }
  });
}
