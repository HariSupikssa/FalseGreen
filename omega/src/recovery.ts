import { randomUUID } from "node:crypto";
import {
  appendFileSync, lstatSync, mkdirSync, readFileSync, renameSync, truncateSync, writeFileSync,
} from "node:fs";
import { dirname, resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { isDeepStrictEqual } from "node:util";
import {
  createOmegaDurableTaskJournalRecord, FileOmegaDurableTaskJournalStore,
  isOmegaDurableTaskJournalRecord, normalizeOmegaDurableTaskJournalRecord,
  type OmegaDurableTaskJournalRecord,
} from "@future-agi/omega-core";
import type { AgentWorkflowCheckpoint, AgentWorkflowStreamEvent } from "@future-agi/omega-core/workflow";
import { DiagnosticError, sha256, type Compilation, type SampleInputs, type Selection } from "./tools.js";

function runFolder(id: string): string {
  if (typeof id !== "string" || !/^[A-Za-z0-9_-]{1,48}$/.test(id) ||
      /^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/i.test(id)) {
    throw new DiagnosticError("Invalid run ID: use 1-48 letters, digits, underscores or hyphens");
  }
  return `runs/${id}`;
}

export function checkpointPath(id: string): string {
  return `${runFolder(id)}/omega-checkpoint.json`;
}

export function dispatchTracePath(id: string): string {
  return `${runFolder(id)}/dispatch.log`;
}

export function saveCheckpointAtomic(path: string, checkpoint: unknown): void {
  const temporary = `${path}.${randomUUID()}.tmp`;
  writeFileSync(temporary, JSON.stringify(checkpoint), { flag: "wx", flush: true, mode: 0o600 });
  renameSync(temporary, path);
}

export function appendTrace(path: string, event: unknown): void {
  appendFileSync(path, `${JSON.stringify(event)}\n`, { flush: true, mode: 0o600 });
}

function toolOutput(cp: AgentWorkflowCheckpoint, node: string) {
  const nodes = cp.state.nodes as Record<string, { ok: boolean; content: unknown }>;
  return nodes[node]?.ok ? nodes[node].content : undefined;
}

export function selectionAt(cp: AgentWorkflowCheckpoint): Selection | undefined {
  return toolOutput(cp, "discover") as Selection | undefined;
}

const workers: Record<string, string> = {
  "supervisor-step": "FalseGreen Supervisor", "triage-step": "FalseGreen Triage",
  discover: "fg_discover", check: "fg_check",
};

function requireDirectory(path: string) {
  if (!lstatSync(path, { throwIfNoEntry: false })?.isDirectory()) {
    throw new DiagnosticError("ENOENT or unsafe diagnostic directory");
  }
}

function safeArtifacts(id: string) {
  const folder = runFolder(id);
  requireDirectory(dirname(folder));
  requireDirectory(folder);
  for (const name of ["active.lock", "writer.sqlite", "tool-journal.jsonl", "dispatch.log",
    "omega-checkpoint.json", "checkpoint.pending", "tool-output.json"]) {
    const stat = lstatSync(`${folder}/${name}`, { throwIfNoEntry: false });
    if (stat && (!stat.isFile() || stat.nlink !== 1)) throw new DiagnosticError("Unsafe run artifact");
  }
  // This empty lock database never writes pages; no SQLite sidecar is expected.
  for (const suffix of ["-journal", "-wal", "-shm"]) {
    if (lstatSync(`${folder}/writer.sqlite${suffix}`, { throwIfNoEntry: false })) {
      throw new DiagnosticError("Unsafe lock sidecar");
    }
  }
  return folder;
}

// SQLite holds a kernel byte-range lock across the entire invocation. The file is
// permanent, contains no ownership token and is never unlinked. No PID or TTL race.
function acquire(folder: string) {
  const db = new DatabaseSync(`${folder}/writer.sqlite`);
  try {
    // No application data lives here. A memory rollback journal avoids orphaning
    // SQLite's own rollback sidecar when the very first transaction is killed.
    db.exec("PRAGMA busy_timeout=0; PRAGMA journal_mode=MEMORY; BEGIN IMMEDIATE");
    return db;
  } catch (error) {
    db.close();
    if ((error as { errcode?: number }).errcode === 5) return undefined; // SQLITE_BUSY
    throw new DiagnosticError("Cannot establish exclusive run ownership");
  }
}

// A newline is the append commit marker. Never skip a malformed committed row.
function readLines(path: string, repair: boolean) {
  if (!lstatSync(path, { throwIfNoEntry: false })) return { rows: [], torn: 0 };
  const bytes = readFileSync(path);
  const end = bytes.lastIndexOf(10) + 1;
  const torn = bytes.length - end;
  const rows: Record<string, unknown>[] = [];
  try {
    for (const line of bytes.toString("utf8", 0, end).split("\n").slice(0, -1)) {
      const row = JSON.parse(line);
      if (!row || typeof row !== "object" || Array.isArray(row)) throw new Error();
      rows.push(row);
    }
  } catch {
    throw new DiagnosticError(path.endsWith(".log") ? "Corrupt dispatch trace" : "Corrupt journal receipt");
  }
  if (repair && torn) truncateSync(path, end);
  return { rows, torn };
}

// Check the raw append sequence too: the SDK's fast reader indexes only the
// last row for each key, which would hide a duplicated or missing claim.
function validateRecords(rows: TraceRow[], id: string, workflowId: string, cp: AgentWorkflowCheckpoint) {
  let claim: OmegaDurableTaskJournalRecord | undefined;
  try {
    for (const [index, row] of rows.entries()) {
      if (!isOmegaDurableTaskJournalRecord(row)) throw new Error();
      const record = normalizeOmegaDurableTaskJournalRecord(row);
      const input = record.input as TraceRow;
      const node = ["discover", "check"][Math.floor(index / 2)];
      if (!node || record.taskId !== id || record.epochId !== "runtime" || input.workflowId !== workflowId ||
          input.lineage !== cp.state.toolJournalRunId || input.nodeId !== node || input.name !== workers[node] ||
          (!cp.completedNodeIds.includes(node) && !cp.nextNodeIds.includes(node))) throw new Error();
      if (index % 2 === 0) {
        if (record.status !== "started") throw new Error();
        claim = record;
      } else if (record.status !== "succeeded" || record.identityFingerprint !== claim?.identityFingerprint ||
          record.metadata?.journalClaimId !== claim.metadata?.journalClaimId) throw new Error();
    }
  } catch {
    throw new DiagnosticError("Corrupt or inconsistent journal receipt");
  }
}

// Omega 1.5 protects an append with a directory lock. A kill inside append
// leaves it behind; PID reuse could make the SDK time out. The outer SQLite
// transaction proves no other diagnostic writer can still hold this claim.
// Preserve (never delete) only a matching SDK owner from this run's trace.
function quarantineJournalLock(journal: string, rows: TraceRow[]) {
  const path = `${journal}.lock`;
  if (!lstatSync(path, { throwIfNoEntry: false })) return false;
  requireDirectory(path);
  const file = `${path}/owner.json`;
  const stat = lstatSync(file, { throwIfNoEntry: false });
  if (!stat?.isFile() || stat.nlink !== 1) throw new DiagnosticError("Unsafe journal lock owner");
  const owner = JSON.parse(readFileSync(file, "utf8"));
  if (owner.storePath !== resolve(journal) || !Number.isSafeInteger(owner.pid) ||
      !rows.some(row => row.pid === owner.pid) || typeof owner.token !== "string" || !owner.token) {
    throw new DiagnosticError("Unrecognized journal lock owner");
  }
  renameSync(path, `${journal}.interrupted-${randomUUID()}`);
  return true;
}

function readCheckpoint(path: string) {
  try {
    const bytes = readFileSync(path, "utf8");
    const cp: AgentWorkflowCheckpoint = JSON.parse(bytes);
    return { cp, digest: sha256(bytes) };
  } catch {
    throw new DiagnosticError("Malformed checkpoint JSON or missing checkpoint");
  }
}

function publication(id: string, workflowId: string, rows: Record<string, unknown>[]) {
  const latest = rows.filter(r => r.kind === "checkpoint.saved" || r.kind === "checkpoint.prepared").at(-1);
  const staged = `${runFolder(id)}/checkpoint.pending`;
  const pending = latest?.kind === "checkpoint.prepared";
  const useStage = pending && !!lstatSync(staged, { throwIfNoEntry: false });
  const { cp, digest } = readCheckpoint(useStage ? staged : checkpointPath(id));
  if (!latest || latest.runId !== id || latest.workflowId !== workflowId ||
      latest.sha !== digest || latest.checkpointId !== cp?.id || !cp.graphFingerprint) {
    throw new DiagnosticError("Stale or mismatched checkpoint");
  }
  return { cp, latest, pending, useStage, staged };
}

type TraceRow = Record<string, unknown>;

function safeCheckpointId(value: unknown) {
  return typeof value === "string" && /^workflow_checkpoint_[a-f0-9-]{36}$/.test(value) ? value : null;
}

function historyOf(rows: TraceRow[], steps: string[], active: boolean) {
  const attempts = rows.filter(row => row.kind === "recovery.started");
  return attempts.map((attempt, index) => {
    const end = rows.find(row => row.recoveryId === attempt.recoveryId &&
      (row.kind === "diagnostic.result" || row.kind === "diagnostic.failed"));
    const ongoing = active && index === attempts.length - 1;
    return {
      at: typeof attempt.ts === "string" && Number.isFinite(Date.parse(attempt.ts))
        ? new Date(attempt.ts).toISOString() : null,
      checkpointId: safeCheckpointId(attempt.checkpointId),
      skipped: steps.filter(node => Array.isArray(attempt.skipped) && attempt.skipped.includes(node)),
      durationMs: typeof end?.recoveryMs === "number" ? end.recoveryMs : null,
      status: end ? (end.status === "succeeded" ? "succeeded" : "failed") : ongoing ? "running" : "interrupted",
    };
  });
}

// Snapshot only: no log repair, tool execution, prompts or raw checkpoint data.
export function inspectRun(id: string, workflowId: string, steps: string[]) {
  const folder = safeArtifacts(id);
  const probe = lstatSync(`${folder}/writer.sqlite`, { throwIfNoEntry: false }) ? acquire(folder) : null;
  const active = probe === undefined;
  probe?.close();
  const { rows, torn } = readLines(dispatchTracePath(id), false);
  const { cp, pending } = publication(id, workflowId, rows);
  const completed = cp.completedNodeIds.filter(node => steps.includes(node));
  const next = cp.nextNodeIds.filter(node => steps.includes(node));
  const held = completed.includes("hold");
  const finished = !held && completed.includes("report-step");
  const paused = rows.filter(row => row.kind === "diagnostic.result" || row.kind === "recovery.started").at(-1);
  let status = active ? "running" : "interrupted";
  if (!active && paused?.status === "waiting") status = "waiting";
  if (finished) status = "succeeded";
  if (held || cp.phase === "failed") status = "failed";
  const selected = selectionAt(cp);
  return {
    diagnostic: true, runId: id, workflowId, status, active, testsExecuted: 0,
    checkpointId: safeCheckpointId(cp.id), checkpointPhase: cp.phase,
    publicationPending: pending, incompleteTraceBytes: torn,
    mutationId: selected && /^[a-f0-9]{16}$/.test(selected.mutationId) ? selected.mutationId : null,
    count: Number.isSafeInteger(selected?.count) ? selected?.count : null,
    compiled: completed.includes("check"), currentStep: next[0] ?? null,
    lastCompletedStep: completed.at(-1) ?? null, completed, next,
    remaining: held ? [] : steps.filter(n => n !== "hold" && !completed.includes(n)),
    recoveries: historyOf(rows, steps, active),
  };
}

/** One writer per diagnostic, including repair and validation. */
export class DiagnosticRun {
  readonly id: string;
  readonly workflowId: string;
  readonly mode: "start" | "resume";
  readonly store: FileOmegaDurableTaskJournalStore;
  private readonly owner: DatabaseSync;
  private interrupted?: OmegaDurableTaskJournalRecord;
  private traceReady = false;
  private recoveryId?: string;
  readonly started = performance.now();
  selected?: Selection;
  failure?: string;
  private invocation?: string;
  private nodeId?: string;
  private stepStarted = this.started;

  constructor(id: string, workflowId: string, mode: "start" | "resume") {
    this.id = id;
    this.workflowId = workflowId;
    this.mode = mode;
    const folder = runFolder(id);
    const journal = `${folder}/tool-journal.jsonl`;
    if (mode === "start") mkdirSync(dirname(folder), { recursive: true, mode: 0o700 });
    requireDirectory(dirname(folder));
    if (mode === "start") {
      try {
        mkdirSync(folder, { mode: 0o700 });
      } catch {
        throw new DiagnosticError("Run ID already used or unavailable");
      }
    }
    this.store = new FileOmegaDurableTaskJournalStore(journal);
    const owner = acquire(safeArtifacts(id));
    if (!owner) throw new DiagnosticError("Run is locked; refusing concurrent recovery");
    this.owner = owner;
    this.traceReady = mode === "start";
  }

  close() {
    this.owner.close();
  }

  async restore(inputs: SampleInputs) {
    const { rows, torn } = readLines(dispatchTracePath(this.id), true);
    this.traceReady = true;
    if (torn) this.note("trace.tail-truncated", "repaired", { bytes: torn });
    const { cp, latest, pending, useStage, staged } = publication(this.id, this.workflowId, rows);
    if (pending) {
      // The intent was flushed before the atomic replace. Finish exactly that
      // publication, not an arbitrary newer-looking file in the directory.
      if (useStage) renameSync(staged, checkpointPath(this.id));
      this.published(cp, { recovered: true, workflowRunId: latest.workflowRunId });
    }
    if (cp.phase === "finished" || cp.completedNodeIds.includes("report-step")) {
      throw new DiagnosticError("Run already completed");
    }
    if (cp.phase !== "after_superstep" || cp.nextNodeIds.length !== 1 ||
        cp.completedNodeIds.includes(cp.nextNodeIds[0])) {
      throw new DiagnosticError("Checkpoint is not resumable");
    }
    const original = cp.state.input as Record<string, unknown>;
    if (original?.runId !== this.id || original.diagnostic !== true || typeof original.request !== "string" ||
        original.revision !== inputs.revision || original.sourceSha !== inputs.sourceSha ||
        original.specSha !== inputs.specSha) {
      throw new DiagnosticError("Changed input or diagnostic code; start a new ID");
    }
    this.selected = selectionAt(cp);
    const path = `${runFolder(this.id)}/tool-journal.jsonl`;
    const journal = readLines(path, true);
    if (journal.torn) this.note("journal.tail-truncated", "repaired", { bytes: journal.torn });
    validateRecords(journal.rows, this.id, this.workflowId, cp);
    await this.verifyReceipts(cp);
    if (quarantineJournalLock(path, rows)) this.note("journal.owner-preserved", "repaired");
    await this.reconcile(cp, rows);
    this.recoveryId = randomUUID();
    this.note("recovery.started", "resuming", {
      checkpointId: cp.id, previousWorkflowRunId: latest.workflowRunId,
      skipped: cp.completedNodeIds, next: cp.nextNodeIds,
    });
    return cp;
  }

  async verifyReceipts(cp: AgentWorkflowCheckpoint) {
    const records = await this.store.list({ taskId: this.id });
    for (const node of ["discover", "check"]) {
      if (!cp.completedNodeIds.includes(node)) continue;
      const receipts = records.filter(row => {
        const input = row.input as Record<string, unknown>;
        return input.nodeId === node && input.workflowId === this.workflowId &&
          input.lineage === cp.state.toolJournalRunId && row.status === "succeeded";
      });
      if (receipts.length !== 1 || !isDeepStrictEqual(receipts[0].result, toolOutput(cp, node))) {
        throw new DiagnosticError(`Missing or mismatched ${node} journal receipt`);
      }
    }
  }

  note(kind: string, status: string, fields: Record<string, unknown> = {}) {
    if (!this.traceReady) return;
    const nodeId = this.nodeId;
    appendTrace(dispatchTracePath(this.id), {
      ts: new Date().toISOString(), pid: process.pid, runId: this.id, workflowId: this.workflowId,
      workflowRunId: this.invocation ?? null, diagnostic: true, mode: this.mode, recoveryId: this.recoveryId,
      nodeId: nodeId ?? null, worker: nodeId ? workers[nodeId] ?? nodeId : "Omega",
      mutationId: this.selected?.mutationId ?? null, kind, status,
      durationMs: Math.round(performance.now() - (nodeId ? this.stepStarted : this.started)), ...fields,
    });
  }

  // Only the two pure local tools are repeatable. Never extend this to billed work.
  private async reconcile(cp: AgentWorkflowCheckpoint, rows: Record<string, unknown>[]) {
    const node = cp.nextNodeIds[0];
    if (node !== "discover" && node !== "check") return;
    const evidence = rows.find(r => r.kind === (node === "check" ? "engine.compiled" : "engine.discovered"));
    const records = await this.store.list({ taskId: this.id });
    const pending = records.find(r => (r.input as Record<string, unknown>)?.nodeId === node);
    const path = `${runFolder(this.id)}/tool-output.json`;
    const output = lstatSync(path, { throwIfNoEntry: false }) ? JSON.parse(readFileSync(path, "utf8")) : undefined;
    const recorded = output?.node === node;
    if (!pending && !evidence && !recorded) return;
    const input = pending?.input as Record<string, unknown> | undefined;
    if (!pending || input?.workflowId !== this.workflowId || input.lineage !== cp.state.toolJournalRunId ||
        input.name !== workers[node] || input.superstep !== cp.superstep + 1 || input.attempt !== 1 ||
        !["started", "succeeded"].includes(pending.status)) {
      throw new DiagnosticError("Missing or inconsistent pending journal receipt");
    }
    if (!recorded && !evidence && pending.status === "started") {
      this.interrupted = pending;
      this.note("recovery.retry", "in-flight", { nodeId: node });
      return;
    }
    if (!recorded || output.key !== pending.idempotencyKey || output.digest !== sha256(JSON.stringify(output.result)) ||
        (evidence && evidence.digest !== output.digest) ||
        (node === "check" && output.result.mutationId !== this.selected?.mutationId) ||
        (pending.status === "succeeded" && !isDeepStrictEqual(pending.result, output.result))) {
      throw new DiagnosticError("Inconsistent in-flight tool output");
    }
    if (pending.status === "started") await this.complete(pending, output.result);
    this.note("recovery.replay", "journaled", { nodeId: node, mutationId: output.result.mutationId });
  }

  private async complete(slot: OmegaDurableTaskJournalRecord, result: Selection | Compilation) {
    // Omega 1.5 replays succeeded results but does not append a new result when
    // re-entering an idempotent tool with a started claim. Finish that same slot.
    const record = createOmegaDurableTaskJournalRecord({
      ...slot, updatedAt: new Date().toISOString(), status: "succeeded", result,
    });
    await this.store.save(record);
  }

  // Cache the exact success before logging it, including the crash window before
  // the SDK appends its terminal receipt. Never serialize subprocess output on error.
  async engine<T extends Selection | Compilation>(node: "discover" | "check", operation: () => T): Promise<T> {
    try {
      const claims = (await this.store.list({ taskId: this.id })).filter(row =>
        (row.input as Record<string, unknown>).nodeId === node);
      const [slot] = claims;
      if (claims.length !== 1 || slot.status !== "started") {
        throw new DiagnosticError("Missing active tool claim");
      }
      const result = operation();
      const digest = sha256(JSON.stringify(result));
      saveCheckpointAtomic(`${runFolder(this.id)}/tool-output.json`, { node, key: slot.idempotencyKey, result, digest });
      if (this.interrupted?.idempotencyKey === slot.idempotencyKey) await this.complete(slot, result);
      if ("count" in result) {
        this.selected = result;
        this.note("engine.discovered", "succeeded", { count: result.count, digest });
      } else {
        this.note("engine.compiled", "succeeded", { ...result, digest });
      }
      return result;
    } catch (error) {
      this.failure = error instanceof DiagnosticError ? error.message : "Engine tool failed";
      this.note("engine.failed", "failed", { reason: this.failure });
      throw new DiagnosticError(this.failure);
    }
  }

  event(event: AgentWorkflowStreamEvent) {
    this.invocation = event.workflowRunId;
    this.nodeId = event.nodeId;
    if (event.kind === "workflow.step.started") this.stepStarted = performance.now();
    if (event.kind === "workflow.step.failed") this.failure ??= `Omega node ${event.nodeId} failed`;
    const status = event.step?.status ?? event.kind.split(".").at(-1)!;
    this.note(event.kind, status, { superstep: event.superstep, reason: this.failure });
  }

  save(cp: AgentWorkflowCheckpoint, invocation: string) {
    this.invocation = invocation;
    this.selected = selectionAt(cp);
    const staged = `${runFolder(this.id)}/checkpoint.pending`;
    saveCheckpointAtomic(staged, cp);
    this.note("checkpoint.prepared", cp.phase, { checkpointId: cp.id, sha: sha256(JSON.stringify(cp)) });
    renameSync(staged, checkpointPath(this.id));
    this.published(cp);
  }

  private published(cp: AgentWorkflowCheckpoint, extra = {}) {
    this.note("checkpoint.saved", cp.phase, {
      checkpointId: cp.id, superstep: cp.superstep, next: cp.nextNodeIds, sha: sha256(JSON.stringify(cp)), ...extra,
    });
  }

  finish(status: string) {
    const recoveryMs = this.recoveryId ? Math.round(performance.now() - this.started) : undefined;
    this.note("diagnostic.result", status, { recoveryMs });
  }
}
