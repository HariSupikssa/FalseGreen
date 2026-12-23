// Real Omega graphs with explicit in-process doubles. Never invoke a paid provider here.
import assert from 'node:assert/strict';
import childProcess from 'node:child_process';
import { syncBuiltinESMExports } from 'node:module';
import test from 'node:test';
import { existsSync, mkdirSync, mkdtempSync, rmSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { executeBatch, exclusive, loadCheckpoint, command, engine } from '../dist/batch.js';
import { reviewGraph, workerResult, oncePaid, author } from '../dist/review.js';

function isolated(t) {
  const dir = mkdtempSync(join(tmpdir(), 'fg-omega-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test('batch uses real Omega steps, skips checkpointed jobs and verifies ledger membership', async t => {
  const dir = isolated(t);
  const info = {run:'b-offline', pin:'fixture', jobs:['collect','baseline-1','baseline-2','mutant'], completed:[]};
  const calls = [];
  let fail = true;
  function stub(action, { task } = {}) {
    if (action === 'launch') return { state:'running', attempt:1 };
    if (action === 'finish') {
      if (task === 'mutant' && fail) throw new Error('offline interruption');
      calls.push(task);
      info.completed.push(task);
      return {outcome: task === 'collect' ? 'COLLECTED' : 'PASSED', attempt:1};
    }
    if (action === 'handoff') return [{key:'test-only'}];
    if (action === 'complete') return info;
    throw new Error('unexpected action');
  }
  await assert.rejects(executeBatch(dir, stub, info), /offline interruption/);
  const path = join(dir,'omega-checkpoint.json');
  assert.throws(() => loadCheckpoint(path, {...info, completed:[]}), /disagree/);
  fail = false;
  await executeBatch(dir, stub, info);
  await executeBatch(dir, stub, info);
  assert.deepEqual(calls, info.jobs);
  const {cp} = JSON.parse(readFileSync(path));
  assert.equal(cp.phase, 'finished');
  assert.match(JSON.stringify(cp.state.nodes.triage), /test-only/);
});

test('batch denies active owners, unsafe IDs and bad targets', async t => {
  const dir = isolated(t);
  await exclusive(dir, () => assert.rejects(exclusive(dir, async () => {}), /active/));
  await assert.rejects(command('run', '../unsafe', 'sample'), /Invalid/);
  await assert.rejects(command('run', 'b-offline', 'unknown'), /Usage/);
});

test('Python bridge isolates temp paths and cleans up after a rejected request', t => {
  const spawn = t.mock.method(childProcess, 'spawnSync');
  syncBuiltinESMExports();
  t.after(() => {
    spawn.mock.restore();
    syncBuiltinESMExports();
  });
  assert.throws(() => engine('../unsafe')('status'), /Unsafe/);
  const {env} = spawn.mock.calls[0].arguments[2];
  assert.equal(env.TEMP, env.TMP);
  assert.equal(env.TEMP, env.TMPDIR);
  assert.notEqual(env.TEMP, tmpdir());
  assert.equal(existsSync(env.TEMP), false);
});

const item = {record:{mutation:{key:'test'},diff:'fixture'},files:{'shop.py':'','spec.md':'','tests/test_shop.py':''}};
const caps = {GEMINI:1,TIRION:1};
function offlineLedger() {
  const records = new Map();
  return (action, args) => {
    if (action === 'review-reserve') {
      if (records.get(args.provider) === 'pending') throw new Error('unknown, do not retry');
      const cached = records.get(args.provider);
      if (!cached) records.set(args.provider, 'pending');
      return {id:args.provider, cached};
    }
    if (action === 'review-settle') {
      if (args.result) records.set(args.provider, args.result);
      return;
    }
    if (action === 'review-evidence') return args.response;
    if (action === 'review-validate') return {status:'offline validation double',sonar:'unscanned'};
    throw new Error('unexpected action');
  };
}

test('real Omega review graph never dispatches unsupported decisions or repeats completed calls', async t => {
  const dir = isolated(t);
  const call = offlineLedger();
  let decisions = 0, authors = 0;
  const services = {
    async decide() { decisions++; return {response:{verdict:'killable'}, usage:{}}; },
    async author() { authors++; return {offline:true}; },
  };
  for (let i = 0; i < 2; i++) {
    const result = await reviewGraph(dir, call, item, 'offline', caps, services);
    assert.equal(result.status, 'offline validation double');
  }
  assert.equal(decisions, 1);
  assert.equal(authors, 1);
  services.decide = async () => ({response:{verdict:'needs_human'}});
  assert.equal((await reviewGraph(dir, offlineLedger(), item, 'offline', caps, services)).status, 'needs_human');
  assert.equal(authors, 1);
});

test('provider timeout or malformed worker response fails closed without another paid dispatch', async t => {
  const call = offlineLedger();
  let count = 0;
  const timeout = async () => { count++; throw new Error('timeout'); };
  await assert.rejects(oncePaid(call,'TIRION','test',1,timeout), /unknown/);
  await assert.rejects(oncePaid(call,'TIRION','test',1,timeout), /do not retry/);
  assert.equal(count, 1);
  await assert.rejects(reviewGraph(isolated(t), offlineLedger(), item, 'offline', caps, {decide:timeout}), /unknown/);
  assert.throws(() => workerResult('not-json'));
  assert.throws(() => workerResult('{"outcome":{"status":"failed"}}'));
  assert.deepEqual(workerResult('{"outcome":{"status":"completed"},"structured_output":{"test":1}}'), {test:1});
  const dir = isolated(t);
  await assert.rejects(author('relative','test','offline',item,call,dir), /Absolute/);
  await assert.rejects(author(process.execPath,'test','offline',item,call,dir), /did not complete/);
  const workspace = join(dir, 'review-worker');
  assert.equal(existsSync(workspace), false);
  mkdirSync(workspace);
  await assert.rejects(author(process.execPath,'test','offline',item,call,dir), {code:'EEXIST'});
  assert.equal(existsSync(workspace), true);
});
