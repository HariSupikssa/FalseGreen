// Real Phase B proof. Rendezvous only after Docker says the fourth mutant is running.
import { fork, execFileSync } from 'node:child_process';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';

const [id, target] = process.argv.slice(2);
if (process.send) {
  const { command } = await import('../dist/batch.js');
  await command('run', id, target, async event => {
    process.send(event);
    await once(process, 'message');
  });
} else {
  const child = fork(fileURLToPath(import.meta.url), [id, target], { windowsHide: true });
  const closed = once(child, 'close');
  const event = await Promise.race([once(child, 'message').then(([msg]) => msg), closed.then(() => null)]);
  if (!event) throw new Error('No live mutant observed');
  const { id: container, task } = event;
  try {
    const state = execFileSync('docker', ['container', 'inspect', '--format',
      '{{.State.Running}} {{index .Config.Labels "falsegreen.run"}} {{index .Config.Labels "falsegreen.task"}}',
      container], { encoding: 'utf8', timeout: 10000 }).trim();
    if (state !== `true ${id} ${task}` || event.pid !== child.pid) throw new Error('No matching active job');
    const at = new Date().toISOString();
    if (!child.kill('SIGKILL')) throw new Error('Child did not terminate');
    const [code, signal] = await closed;
    const proof = { at, state, event, code, signal, exited: new Date().toISOString() };
    const { runPath } = await import('../dist/batch.js');
    const { saveCheckpointAtomic } = await import('../dist/recovery.js');
    saveCheckpointAtomic(join(runPath(id), 'kill.json'), proof);
    console.log(JSON.stringify(proof));
  } finally {
    if (child.connected) child.disconnect();
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL');
  }
}
