// Tests against the REAL crew.ts orchestration with fake engine/LLM/Tirion/Sonar.
import assert from "node:assert/strict";
import test from "node:test";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { loadConfig, makeDeps, parseVerdict, runNight, runShift, realWatchIO, textOf, execProcess, withRetry } from "../dist/crew.js";

const ENV = { FG_RUN_ID: "r1", FG_TARGET_REPO: "/repo", FG_TARGET_SOURCES: "a.py,b.py", LLM_API_KEY: "k", FG_ALLOW_IMPORTS: "pkg" };

function cfgIn(root) {
  return { ...loadConfig(ENV), root };
}

test("loadConfig reads env, applies defaults and requires the essentials", () => {
  const cfg = loadConfig(ENV);
  assert.deepEqual(cfg.sources, ["a.py", "b.py"]);
  assert.equal(cfg.llm.baseUrl, "https://api.llama.com/compat/v1");
  assert.deepEqual(cfg.allowImports, ["pkg"]);
  assert.throws(() => loadConfig({}), /missing required env FG_RUN_ID/);
});

test("textOf flattens string or content parts", () => {
  assert.equal(textOf("hi"), "hi");
  assert.equal(textOf([{ text: "a" }, { type: "x" }, { text: "b" }]), "ab");
  assert.equal(textOf(undefined), "");
});

test("parseVerdict accepts evidenced verdicts and never auto-judges anything else", () => {
  const ok = parseVerdict('noise {"verdict":"killable","rationale":"line 5 now returns a different boundary value"} tail');
  assert.equal(ok.verdict, "killable");
  for (const bad of ["not json", '{"verdict":"killable","rationale":"short"}', '{"verdict":"maybe","rationale":"x".repeat(40)}']) {
    assert.equal(parseVerdict(bad).verdict, "needs_human");
  }
});

function fakeEngine(state) {
  return async (args) => {
    state.calls.push(args[0]);
    switch (args[0]) {
      case "sweep": return { status: "ok", sweep_status: state.sweepsLeft-- > 0 ? "partial" : "done", ran: 1, remaining: 1 };
      case "survivors": return { status: "ok", items: args.includes("NEEDS_TEST") ? state.needs : state.survivors };
      case "check-candidate": {
        state.candidateFiles.push(readFileSync(args[args.indexOf("check-candidate") + 4], "utf8"));
        return { status: "ok", verdict: state.verdicts.shift(), reasons: ["mutant survived"] };
      }
      case "report": return { status: "ok", markdown: "# report\n" };
      default: return { status: "ok" };
    }
  };
}

const item = (attempts = 0) => ({ key: "k1", operator: "CMP", replacement: "GtE->Gt", function: "f", line: 3, diff: "-a\n+b", function_source: "def f(): ...", attempts });

function deps(state, over = {}) {
  return {
    engine: fakeEngine(state),
    triage: async () => ({ verdict: "killable", rationale: "x".repeat(30) }),
    author: async () => "def test_x():\n    assert 1\n",
    sonar: async () => "passed",
    narrate: async () => "all good",
    log: (event) => state.events.push(event),
    ...over,
  };
}

test("runNight runs every role in order, retries rejected tests, and gates on Sonar", async () => {
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  mkdirSync(join(root, "runs", "r1", "patches"), { recursive: true });
  writeFileSync(join(root, "runs", "r1", "patches", "k1.patch"), "diff", "utf8");
  const state = { calls: [], events: [], sweepsLeft: 1, survivors: [item()], needs: [item()], verdicts: ["rejected", "accepted"], candidateFiles: [] };
  const feedback = [];
  await runNight(cfgIn(root), deps(state, { author: async (_i, fb) => { feedback.push(fb); return "def test_x():\n    assert 1\n"; } }));
  assert.deepEqual(state.calls.filter((c, i, a) => a.indexOf(c) === i), ["sweep", "survivors", "verdict", "check-candidate", "record-gate", "report"]);
  assert.equal(state.calls.filter((c) => c === "sweep").length, 3); // 2 sources, first needs a second slice
  assert.deepEqual(feedback, ["", "mutant survived"]);
  assert.equal(state.candidateFiles.length, 2);
  assert.ok(state.events.includes("gate") && state.events.at(-1) === "night_done");
  const report = readFileSync(join(root, "runs", "r1", "morning-report.md"), "utf8");
  assert.match(report, /# report[\s\S]*all good/);
});

test("runNight resumes: attempts already spent are not repeated, no patches means unscanned", async () => {
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const state = { calls: [], events: [], sweepsLeft: 0, survivors: [], needs: [item(3), item(2)], verdicts: ["accepted"], candidateFiles: [] };
  let authored = 0;
  let gateCalled = false;
  await runNight(cfgIn(root), deps(state, {
    author: async () => { authored++; return authored === 1 ? null : "def test_y():\n    assert 2\n"; },
    sonar: async () => { gateCalled = true; return "passed"; },
  }));
  assert.equal(authored, 1); // item(3) skipped entirely; item(2) gets its one remaining attempt
  assert.equal(state.candidateFiles.length, 0);
  assert.equal(gateCalled, false);
  assert.ok(state.calls.includes("record-gate"));
});

test("runNight refuses to mutate when the baseline suite already fails", async () => {
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const state = { calls: [], events: [] };
  await assert.rejects(runNight(cfgIn(root), deps(state, { engine: async () => ({ status: "ok", sweep_status: "baseline_failed" }) })), /baseline/);
});

test("makeDeps.engine validates the JSON boundary and surfaces blocked results", async () => {
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const mk = (stdout, code = 0) => makeDeps(cfgIn(root), { env: {}, run: async () => ({ code, stdout }), ask: async () => "", tirion: async () => ({ blocked: true }) });
  const good = await mk('warn\n{"cli_version":"fg-cli/1","command":"report","status":"ok","markdown":"m"}\n').engine(["report"]);
  assert.equal(good.markdown, "m");
  await assert.rejects(mk("garbage").engine(["report"]), /no JSON/);
  await assert.rejects(mk('{"cli_version":"fg-cli/1","command":"report","status":"blocked","reason":"nope"}', 3).engine(["report"]), /blocked: nope/);
  await assert.rejects(mk('{"cli_version":"v9","command":"report","status":"ok"}').engine(["report"]), /boundary/i);
});

test("makeDeps.triage and narrate go through the model; narrate degrades honestly", async () => {
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const base = { env: {}, run: async () => ({ code: 0, stdout: "" }), tirion: async () => ({ blocked: true }) };
  const verdictJson = JSON.stringify({ verdict: "equivalent", rationale: "the changed branch is unreachable for any input" });
  const d = makeDeps(cfgIn(root), { ...base, ask: async () => verdictJson });
  assert.equal((await d.triage(item())).verdict, "equivalent");
  assert.equal(await d.narrate("md"), verdictJson);
  const broken = makeDeps(cfgIn(root), { ...base, ask: async () => { throw new Error("429"); } });
  assert.match(await broken.narrate("md"), /narrative unavailable/);
});

test("makeDeps.author builds a Tirion task, returns the file it wrote, and null when blocked", async () => {
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const repo = mkdtempSync(join(tmpdir(), "fg-repo-"));
  writeFileSync(join(repo, "mod.py"), "x = 1\n", "utf8");
  mkdirSync(join(repo, ".git"));
  const cfg = { ...cfgIn(root), repo };
  let seen;
  const writer = (blocked) => async ({ argv }) => {
    seen = argv;
    const work = argv[argv.indexOf("-C") + 1];
    assert.ok(existsSync(join(work, "mod.py")) && !existsSync(join(work, ".git")));
    mkdirSync(join(work, "tests"), { recursive: true });
    writeFileSync(join(work, "tests", "test_fg_k1.py"), "def test_a():\n    assert 1 == 1\n", "utf8");
    return { blocked };
  };
  const base = { env: {}, run: async () => ({ code: 0, stdout: "" }), ask: async () => "" };
  const ok = await makeDeps(cfg, { ...base, tirion: writer(false) }).author(item(), "previous problem");
  assert.match(ok, /def test_a/);
  assert.ok(seen.includes("--session-id"));
  const task = readFileSync(seen[seen.indexOf("--prompt") + 1].slice(1), "utf8");
  assert.match(task, /previous problem/);
  assert.equal(await makeDeps(cfg, { ...base, tirion: writer(true) }).author(item(), ""), null);
});

test("makeDeps.sonar is unscanned without credentials and maps scanner exit codes otherwise", async () => {
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const repo = mkdtempSync(join(tmpdir(), "fg-repo-"));
  const cfg = { ...cfgIn(root), repo };
  const calls = [];
  const run = (code) => async (bin, args) => { calls.push(bin); return { code, stdout: "" }; };
  const noCreds = makeDeps(cfg, { env: {}, run: run(0), ask: async () => "", tirion: async () => ({ blocked: true }) });
  assert.equal(await noCreds.sonar(["p.patch"]), "unscanned");
  const env = { SONAR_TOKEN: "t", SONAR_ORGANIZATION: "o", SONAR_PROJECT_KEY_TARGET: "p" };
  const pass = makeDeps(cfg, { env, run: run(0), ask: async () => "", tirion: async () => ({ blocked: true }) });
  assert.equal(await pass.sonar(["p.patch"]), "passed");
  assert.deepEqual(calls, ["git", "docker"]);
  const fail = makeDeps(cfg, { env, run: run(1), ask: async () => "", tirion: async () => ({ blocked: true }) });
  assert.equal(await fail.sonar([]), "failed");
});

test("execProcess captures stdout and reports a missing binary as code -1", async () => {
  const ok = await execProcess(process.execPath, ["-e", "console.log('hi')"]);
  assert.deepEqual([ok.code, ok.stdout.trim()], [0, "hi"]);
  assert.equal((await execProcess("definitely-not-a-binary-xyz", [])).code, -1);
});

test("runShift stays on duty: idle polls are logged as idle, upstream movement reruns the pipeline", async () => {
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const state = { calls: [], events: [], sweepsLeft: 0, survivors: [], needs: [], verdicts: [], candidateFiles: [] };
  const cfg = { ...cfgIn(root), minRuntimeMs: 3 * 600_000, pollMs: 600_000 };
  let clock = 0;
  const heads = ["a", "a", "b", "b"];
  const io = { now: () => clock, startedAt: () => 0, sleep: async (ms) => { clock += ms; }, head: async () => heads.shift() };
  await runShift(cfg, deps(state), io);
  assert.equal(state.events.filter((e) => e === "night_start").length, 2);
  assert.equal(state.events.filter((e) => e === "watch").length, 3);
  assert.equal(state.events.at(-1), "shift_done");
});

test("realWatchIO fetches then reads upstream HEAD", async () => {
  const calls = [];
  const io = realWatchIO(loadConfig(ENV), async (bin, args) => { calls.push(args.at(-1)); return { code: 0, stdout: "abc123\n" }; });
  assert.equal(await io.head(), "abc123");
  assert.deepEqual(calls, ["-q", "FETCH_HEAD"]);
  assert.ok(io.now() > 0);
  await io.sleep(1);
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const cfg = { ...loadConfig(ENV), root };
  assert.ok(Math.abs(realWatchIO(cfg).startedAt() - Date.now()) < 5000); // no log yet: starts now
  mkdirSync(join(root, "runs", "r1"), { recursive: true });
  writeFileSync(join(root, "runs", "r1", "run.log"), '{"ts": "2026-12-23T09:16:00+00:00", "event": "start"}\n{"ts":"2026-12-23T11:00:00Z"}\n', "utf8");
  assert.equal(realWatchIO(cfg).startedAt(), Date.parse("2026-12-23T09:16:00Z"));
});

test("withRetry waits between attempts and throws the last error", async () => {
  const waits = [];
  let n = 0;
  const flaky = async () => { if (++n < 3) throw new Error("net"); return "ok"; };
  assert.equal(await withRetry(flaky, [1, 2, 3], async (ms) => { waits.push(ms); }), "ok");
  assert.deepEqual(waits, [1, 2]);
  await assert.rejects(withRetry(async () => { throw new Error("down"); }, [1], async () => {}), /down/);
});

test("a failing model call does not kill the night: the survivor stays queued", async () => {
  const root = mkdtempSync(join(tmpdir(), "fg-crew-"));
  const state = { calls: [], events: [], sweepsLeft: 0, survivors: [item()], needs: [item()], verdicts: [], candidateFiles: [] };
  await runNight(cfgIn(root), deps(state, {
    triage: async () => { throw new Error("fetch failed"); },
    author: async () => { throw new Error("tirion crashed"); },
  }));
  assert.ok(state.events.includes("triage_error") && state.events.includes("author_error"));
  assert.ok(!state.calls.includes("verdict") && state.events.at(-1) === "night_done");
});
