import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { expect, it, vi } from 'vitest';
import { createNativeMovieTransports } from './native-control-transport.js';
import { confirmsStoppedRegistration } from './qbittorrent-registration.js';
import type { RegistrationPlan } from './registration-repository.js';

it('registers through the actual Python socket, pending application plan and native dispatch journal', async () => {
  const root = fileURLToPath(new URL('../../../../', import.meta.url));
  const child = spawn(
    'uv',
    ['run', '--frozen', '--group', 'ci', 'python', 'scripts/tests/native_registration_fixture.py'],
    {
      cwd: root,
      shell: false,
      stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONPATH: join(root, 'scripts'), PYTHONDONTWRITEBYTECODE: '1' },
    },
  );
  interface Bootstrap {
    readonly socketPath: string;
    readonly now: number;
    readonly plan: RegistrationPlan;
    readonly artifact: string;
  }
  let output = '';
  let diagnostics = '';
  let ready: (value: Bootstrap) => void = () => undefined;
  let refused: (error: Error) => void = () => undefined;
  let booted = false;
  const bootstrap = new Promise<Bootstrap>((yes, no) => {
    ready = yes;
    refused = no;
  });
  const timer = setTimeout(() => {
    refused(new Error('Synthetic registration timeout'));
    child.kill('SIGKILL');
  }, 15_000);
  child.stdout.on('data', (part: Buffer) => {
    output += part.toString('utf8');
    if (Buffer.byteLength(output) > 16 * 1024) {
      child.kill('SIGKILL');
      return;
    }
    const end = output.indexOf('\n');
    if (!booted && end >= 0) {
      booted = true;
      try {
        ready(JSON.parse(output.slice(0, end)) as Bootstrap);
      } catch {
        refused(new Error('Synthetic bootstrap invalid'));
        child.kill('SIGKILL');
      }
    }
  });
  child.stderr.on('data', (part: Buffer) => {
    diagnostics += part.toString('utf8');
    if (Buffer.byteLength(diagnostics) > 16 * 1024) {
      diagnostics = 'Synthetic diagnostic budget';
      child.kill('SIGKILL');
    }
  });
  const exited = new Promise<number | null>((accept) =>
    child.once('close', (code) => {
      if (!booted) refused(new Error('Synthetic registration unavailable'));
      accept(code);
    }),
  );
  child.on('error', () => refused(new Error('Synthetic registration unavailable')));
  child.stdin.on('error', () => undefined);
  try {
    const info = await bootstrap;
    const transports = createNativeMovieTransports({
      socketPath: info.socketPath,
      client: info.plan,
      credential: {
        name: 'retrieval-control-test',
        key: Uint8Array.from({ length: 32 }, (_, index) => index),
        expiresAtMs: info.now + 60_000,
      },
      now: () => info.now,
      timeoutMs: 2000,
    });
    const canDispatch = vi.fn(() => true);
    await transports.register.registerStopped(
      info.plan,
      Buffer.from(info.artifact, 'base64'),
      canDispatch,
      new AbortController().signal,
    );
    expect(canDispatch.mock.calls.length).toBeGreaterThanOrEqual(3);
    const observation = await transports.register.read(info.plan, new AbortController().signal);
    expect(observation).toBeDefined();
    if (!observation) throw new Error('Missing stopped registration');
    expect(confirmsStoppedRegistration(info.plan, observation, info.now)).toBe(true);
    await expect(
      transports.register.registerStopped(
        info.plan,
        Buffer.from(info.artifact, 'base64'),
        () => false,
        new AbortController().signal,
      ),
    ).rejects.toThrow('withdrawn');
    await expect(
      transports.register.registerStopped(
        { ...info.plan, state: 'accepted' },
        Buffer.from(info.artifact, 'base64'),
        () => true,
        new AbortController().signal,
      ),
    ).rejects.toThrow('artifact');
    const missing = await transports.register.read(
      { ...info.plan, sourceId: 'different' },
      new AbortController().signal,
    );
    expect(missing).toBeUndefined();
  } finally {
    child.stdin.end('stop\n');
    const code = await exited;
    clearTimeout(timer);
    expect(code, diagnostics).toBe(0);
  }
  expect(JSON.parse(output.trim().split('\n').at(-1) ?? 'null')).toEqual({ adds: 1, renames: 1 });
}, 30_000);
