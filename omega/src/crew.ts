/**
 * FalseGreen night crew on Omega. Roles hand work to each other through the
 * durable ledger (never through memory), so a killed process resumes exactly
 * where it stopped:
 *
 *   Scout    (engine, Docker)   sweep mutants, resumable per mutant
 *   Triage   (Omega agent, LLM) judge each survivor from cited code evidence
 *   Author   (Tirion worker)    write the regression test, test files only
 *   Verifier (engine, Docker)   test must pass on original, FAIL on mutant, stay stable
 *   Gate     (SonarQube Cloud)  nothing is marked ready until the gate passes
 *   Reporter (Omega agent, LLM) honest morning report
 */
import { spawn } from "node:child_process";
import { appendFileSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chatCompletionsModel, runAgent } from "@future-agi/omega-core";
import { assertBoundary, runTirion, tirionArgv } from "./tools.ts";

export interface CrewConfig {
  runId: string;
  repo: string;
  sources: string[];
  root: string;
  fgBin: string;
  tirionBin: string;
  tirion: { provider: string; model: string };
  allowImports: string[];
  sweepSliceSecs: number;
  minRuntimeMs: number;
  pollMs: number;
  llm: { baseUrl: string; apiKey: string; model: string; minIntervalMs: number };
}

export interface Survivor {
  key: string;
  operator: string;
  replacement: string;
  function: string;
  line: number;
  diff: string;
  function_source: string;
  attempts: number;
}

export type Verdict = { verdict: "killable" | "equivalent" | "needs_human"; rationale: string };
export type GateState = "passed" | "failed" | "unscanned";
// shortcut: engine envelopes are loosely typed JSON, tightened by assertBoundary only.
export type Envelope = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

export interface Deps {
  engine(args: string[]): Promise<Envelope>;
  triage(item: Survivor): Promise<Verdict>;
  author(item: Survivor, feedback: string): Promise<string | null>;
  sonar(patches: string[]): Promise<GateState>;
  narrate(reportMarkdown: string): Promise<string>;
  log(event: string, fields?: Record<string, unknown>): void;
}

export function loadConfig(env: NodeJS.ProcessEnv = process.env): CrewConfig {
  const need = (k: string): string => {
    const v = env[k];
    if (!v) throw new Error(`missing required env ${k}`);
    return v;
  };
  return {
    runId: need("FG_RUN_ID"),
    repo: need("FG_TARGET_REPO"),
    sources: need("FG_TARGET_SOURCES").split(",").filter(Boolean),
    root: env.FG_ROOT ?? ".",
    fgBin: env.FG_BIN ?? "falsegreen",
    tirionBin: env.TIRION_BIN ?? "/root/.local/bin/tirion",
    tirion: { provider: env.TIRION_PROVIDER ?? "meta", model: env.TIRION_MODEL ?? "muse-ember-1.0" },
    allowImports: (env.FG_ALLOW_IMPORTS ?? "").split(",").filter(Boolean),
    sweepSliceSecs: Number(env.FG_SWEEP_SLICE_SECS ?? 900),
    minRuntimeMs: Number(env.FG_MIN_RUNTIME_HOURS ?? 0) * 3_600_000,
    pollMs: Number(env.FG_WATCH_POLL_MINS ?? 10) * 60_000,
    llm: {
      baseUrl: env.LLM_BASE_URL ?? "https://api.llama.com/compat/v1",
      apiKey: need("LLM_API_KEY"),
      model: env.LLM_MODEL ?? "Llama-4-Maverick-17B-128E-Instruct-FP8",
      minIntervalMs: Number(env.LLM_MIN_INTERVAL_MS ?? 4000),
    },
  };
}

export function textOf(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content.map((p) => (p && typeof p === "object" && "text" in p ? String((p as { text: unknown }).text) : "")).join("");
}

/** Unsupported or malformed model claims never auto-judge a mutant: they become needs_human. */
export function parseVerdict(text: string): Verdict {
  const match = /\{[\s\S]*\}/.exec(text);
  try {
    const parsed = JSON.parse(match ? match[0] : "") as Record<string, unknown>;
    const verdict = parsed.verdict;
    const rationale = typeof parsed.rationale === "string" ? parsed.rationale.trim() : "";
    if ((verdict === "killable" || verdict === "equivalent" || verdict === "needs_human") && rationale.length >= 20) {
      return { verdict, rationale };
    }
  } catch {
    /* falls through to needs_human */
  }
  return { verdict: "needs_human", rationale: "model output was not a well-formed, evidenced verdict" };
}

export async function runNight(cfg: CrewConfig, deps: Deps): Promise<void> {
  const { runId, repo, sources, root } = cfg;
  const base = ["--root", root];
  deps.log("night_start", { runId });

  // 1. Scout: resumable sweep, in slices so progress is logged and kill -9 loses at most one mutant.
  for (const source of sources) {
    for (;;) {
      const r = await deps.engine(["sweep", repo, source, runId, ...base, "--max-seconds", String(cfg.sweepSliceSecs)]);
      if (r.sweep_status === "baseline_failed") throw new Error("baseline test suite fails: refusing to mutate");
      if (r.sweep_status === "done") break;
      deps.log("scout_slice", { source, ran: r.ran, remaining: r.remaining, mutants: r.mutants });
    }
  }

  // 2. Triage: every survivor gets a recorded verdict exactly once (status leaves SURVIVED).
  const pending = await deps.engine(["survivors", repo, runId, ...base]);
  for (const item of pending.items as Survivor[]) {
    try {
      const v = await deps.triage(item);
      await deps.engine(["verdict", runId, item.key, v.verdict, v.rationale, ...base]);
      deps.log("triage", { key: item.key, verdict: v.verdict });
    } catch (err) {
      deps.log("triage_error", { key: item.key, error: String(err).slice(0, 200) }); // stays SURVIVED: next pass retries it
    }
  }

  // 3. Author + Verifier: Tirion writes, the Docker engine proves it (differential validation).
  const needs = await deps.engine(["survivors", repo, runId, ...base, "--status", "NEEDS_TEST"]);
  const scratch = mkdtempSync(join(tmpdir(), "fg-cand-"));
  try {
    for (const item of needs.items as Survivor[]) {
      let feedback = "";
      for (let attempt = item.attempts; attempt < 3; attempt++) {
        let test: string | null = null;
        try {
          test = await deps.author(item, feedback);
        } catch (err) {
          deps.log("author_error", { key: item.key, error: String(err).slice(0, 200) });
          break; // not counted as a spent attempt: the next pass retries
        }
        if (test === null) {
          feedback = "no test file was written";
          continue;
        }
        const file = join(scratch, `test_fg_${item.key}.py`);
        writeFileSync(file, test, "utf8");
        const imports = cfg.allowImports.flatMap((m) => ["--allow-import", m]);
        const res = await deps.engine(["check-candidate", repo, runId, item.key, file, ...base, ...imports]);
        deps.log("author", { key: item.key, attempt, verdict: res.verdict });
        if (res.verdict === "accepted" || res.verdict === "already_accepted") break;
        feedback = (res.reasons as string[]).join("; ");
      }
    }
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }

  // 4. Gate: accepted test-only patches are not "ready" until SonarQube passes.
  const dir = join(root, "runs", runId, "patches");
  const patches = existsSync(dir) ? readdirSync(dir).filter((f) => f.endsWith(".patch")).map((f) => join(dir, f)) : [];
  const gate = patches.length ? await deps.sonar(patches) : "unscanned";
  await deps.engine(["record-gate", runId, gate, ...base]);
  deps.log("gate", { patches: patches.length, gate });

  // 5. Reporter: deterministic facts from the ledger, plus an honest narrative.
  const rep = await deps.engine(["report", runId, ...base]);
  const narrative = await deps.narrate(rep.markdown as string);
  const out = join(root, "runs", runId, "morning-report.md");
  mkdirSync(join(root, "runs", runId), { recursive: true });
  writeFileSync(out, `${rep.markdown}\n## Overnight summary\n\n${narrative}\n`, "utf8");
  deps.log("night_done", { report: out, gate });
}

export interface WatchIO {
  now(): number;
  /** When this run first started (survives restarts), so a pull-the-plug does not restart the shift clock. */
  startedAt(): number;
  sleep(ms: number): Promise<void>;
  /** Upstream HEAD of the target repo (after a fetch). */
  head(): Promise<string>;
}

/**
 * Night shift: do the work, then stay on duty. While the shift lasts, poll the target's upstream
 * and run the whole pipeline again when it moves. Idle polls are logged as idle, never as work.
 */
export async function runShift(cfg: CrewConfig, deps: Deps, io: WatchIO): Promise<void> {
  const started = io.startedAt();
  let last = await io.head();
  await runNight(cfg, deps);
  while (io.now() - started < cfg.minRuntimeMs) {
    await io.sleep(cfg.pollMs);
    const head = await io.head();
    deps.log("watch", { head, changed: head !== last, idle: head === last });
    if (head !== last) {
      last = head;
      await runNight(cfg, deps);
    }
  }
  deps.log("shift_done", { hours: Number(((io.now() - started) / 3_600_000).toFixed(2)) });
}

export function realWatchIO(cfg: CrewConfig, run: Exec = execProcess): WatchIO {
  return {
    now: () => Date.now(),
    startedAt: () => {
      const log = join(cfg.root, "runs", cfg.runId, "run.log");
      const first = existsSync(log) ? /"ts":\s*"([^"]+)"/.exec(readFileSync(log, "utf8").split("\n", 1)[0]) : null;
      return first ? Date.parse(first[1]) : Date.now();
    },
    sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
    async head() {
      await run("git", ["-C", cfg.repo, "fetch", "-q"]);
      const out = await run("git", ["-C", cfg.repo, "rev-parse", "FETCH_HEAD"]);
      return out.stdout.trim();
    },
  };
}

// ---------------------------------------------------------------- real dependencies

export type Exec = (bin: string, args: string[], opts?: { env?: NodeJS.ProcessEnv }) => Promise<{ code: number; stdout: string }>;
export type Ask = (name: string, instructions: string, prompt: string) => Promise<string>;
export type TirionRun = (opts: { bin: string; argv: string[]; timeoutSecs: number }) => Promise<{ blocked: boolean }>;

export const execProcess: Exec = (bin, args, opts = {}) =>
  new Promise((resolve) => {
    const child = spawn(bin, args, { shell: false, ...opts });
    let stdout = "";
    child.stdout.on("data", (d) => { stdout += String(d); });
    child.stderr.on("data", () => { /* may contain secrets: never logged raw */ });
    child.on("error", () => resolve({ code: -1, stdout }));
    child.on("close", (code) => resolve({ code: code ?? -1, stdout }));
  });

/** Retry a flaky call with growing waits; the last error is thrown. */
export async function withRetry<T>(fn: () => Promise<T>, waitsMs: number[], sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))): Promise<T> {
  for (let i = 0; ; i++) {
    try {
      return await fn();
    } catch (err) {
      if (i >= waitsMs.length) throw err;
      await sleep(waitsMs[i]);
    }
  }
}

/** LLM call through an Omega agent, paced to respect free-tier rate limits. */
export function omegaAsk(cfg: CrewConfig): Ask {
  const provider = chatCompletionsModel({ id: "llm", baseUrl: cfg.llm.baseUrl, apiKey: cfg.llm.apiKey, model: cfg.llm.model });
  let lastCall = 0;
  return async (name, instructions, prompt) => {
    const wait = lastCall + cfg.llm.minIntervalMs - Date.now();
    if (wait > 0) await new Promise((r) => setTimeout(r, wait));
    lastCall = Date.now();
    const out = await withRetry(() => runAgent({ name, instructions, model: provider.id }, prompt, { providers: [provider] }),
      [5_000, 15_000, 45_000, 120_000]);
    return textOf(out.content);
  };
}

export interface IO { env: NodeJS.ProcessEnv; run: Exec; ask: Ask; tirion: TirionRun }

export function realDeps(cfg: CrewConfig): Deps {
  return makeDeps(cfg, { env: process.env, run: execProcess, ask: omegaAsk(cfg), tirion: runTirion });
}

export function makeDeps(cfg: CrewConfig, io: IO): Deps {
  const runDir = join(cfg.root, "runs", cfg.runId);
  mkdirSync(runDir, { recursive: true });
  const copyRepo = (dest: string): void =>
    cpSync(cfg.repo, dest, { recursive: true, filter: (s) => !/[\\/]\.git([\\/]|$)/.test(s) });
  return {
    log: (event, fields = {}) =>
      appendFileSync(join(runDir, "run.log"), `${JSON.stringify({ ts: new Date().toISOString(), event, ...fields })}\n`),
    async engine(args) {
      const { code, stdout } = await io.run(cfg.fgBin, args);
      const line = stdout.trim().split("\n").filter(Boolean).pop() ?? "";
      let parsed: Envelope;
      try { parsed = JSON.parse(line) as Envelope; } catch { throw new Error(`engine ${args[0]} gave no JSON (exit ${code})`); }
      assertBoundary(parsed);
      const env: Envelope = parsed;
      if (env.status !== "ok") throw new Error(`engine ${args[0]} ${env.status}: ${String(env.reason)}`);
      return env;
    },
    async triage(item) {
      const text = await io.ask(
        "FalseGreen Triage",
        "You review ONE surviving mutant: the test suite still passed after this one-line change. Decide from the code shown only. " +
          'Reply with JSON only: {"verdict":"killable|equivalent|needs_human","rationale":"cite the changed line and the observable behaviour that differs"}. ' +
          "killable = a plain unit test on the public behaviour would fail for the mutant. equivalent = no observable difference. " +
          "If you are unsure, or the intended behaviour is not clear from the code, answer needs_human.",
        `Function ${item.function} (line ${item.line}):\n${item.function_source}\n\nMutation (${item.operator} ${item.replacement}):\n${item.diff}`,
      );
      return parseVerdict(text);
    },
    async author(item, feedback) {
      const work = join(runDir, "tirion", item.key);
      rmSync(work, { recursive: true, force: true });
      copyRepo(work);
      const rel = `tests/test_fg_${item.key}.py`;
      const taskFile = join(work, "..", `${item.key}.task.md`);
      const schemaFile = join(work, "..", `${item.key}.schema.json`);
      const resultFile = join(work, "..", `${item.key}.result.json`);
      writeFileSync(taskFile, [
        `Create exactly one new file: ${rel}. Do not modify or delete any other file.`,
        `It must contain 1-3 pytest tests for \`${item.function}\` that PASS on the current code and would FAIL if this mutation were applied:`,
        "```diff", item.diff, "```",
        `Import only from: ${cfg.allowImports.join(", ")}, pytest, math. No skips, xfail, network, file or process access. Assert concrete values.`,
        "Do not run the tests; an external verifier runs them against the original and the mutant.",
        feedback ? `Your previous attempt was rejected: ${feedback}` : "",
      ].join("\n"), "utf8");
      writeFileSync(schemaFile, JSON.stringify({ type: "object", properties: { summary: { type: "string" } }, required: ["summary"] }), "utf8");
      const argv = tirionArgv({ worktree: work, taskFile, schemaFile, resultFile, sessionId: `fg-${cfg.runId}-${item.key}`, timeoutSecs: 600,
        provider: cfg.tirion.provider, model: cfg.tirion.model });
      const res = await io.tirion({ bin: cfg.tirionBin, argv, timeoutSecs: 660 });
      const file = join(work, ...rel.split("/"));
      return !res.blocked && existsSync(file) ? readFileSync(file, "utf8") : null;
    },
    async sonar(patches) {
      const { SONAR_TOKEN, SONAR_ORGANIZATION, SONAR_PROJECT_KEY_TARGET } = io.env;
      if (!SONAR_TOKEN || !SONAR_ORGANIZATION || !SONAR_PROJECT_KEY_TARGET) return "unscanned";
      const copy = mkdtempSync(join(tmpdir(), "fg-sonar-"));
      try {
        copyRepo(copy);
        for (const p of patches) await io.run("git", ["-C", copy, "apply", p]);
        const r = await io.run("docker", ["run", "--rm", "-e", "SONAR_TOKEN", "-v", `${copy}:/usr/src`, "sonarsource/sonar-scanner-cli",
          `-Dsonar.organization=${SONAR_ORGANIZATION}`, `-Dsonar.projectKey=${SONAR_PROJECT_KEY_TARGET}`,
          "-Dsonar.host.url=https://sonarcloud.io", "-Dsonar.qualitygate.wait=true"], { env: { ...io.env, SONAR_TOKEN } });
        return r.code === 0 ? "passed" : "failed";
      } finally {
        rmSync(copy, { recursive: true, force: true });
      }
    },
    async narrate(markdown) {
      try {
        return await io.ask(
          "FalseGreen Reporter",
          "Write a morning report for an engineer in under 150 words: what ran, what was found, what needs their approval. " +
            "Be honest: state failures, rejected tests, interruptions and anything unscanned. Never claim more than the numbers show.",
          markdown,
        );
      } catch {
        return "(narrative unavailable: the model call failed; the numbers above come straight from the ledger)";
      }
    },
  };
}
