import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { createNativeMovieTransports } from './native-control-transport.js';
import type { CacheGeneration } from './cache-repository.js';
import type { RegistrationPlan } from './registration-repository.js';

it('reobserves completed preparation through the actual Python socket without replaying native effects', async () => {
  const root = fileURLToPath(new URL('../../../../', import.meta.url));
  const child = spawn(
    'uv',
    ['run', '--frozen', '--group', 'ci', 'python', 'scripts/tests/native_preparation_fixture.py'],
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
    readonly generation: CacheGeneration;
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
    refused(new Error('Synthetic preparation timeout'));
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
      if (!booted) refused(new Error('Synthetic preparation unavailable'));
      accept(code);
    }),
  );
  child.on('error', () => refused(new Error('Synthetic preparation unavailable')));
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
    const binding = {
      attemptId: info.generation.attemptId,
      backend: info.generation.backend,
      generationId: info.generation.id,
      expectedBytes: info.generation.expectedBytes,
      layoutFingerprint: info.generation.layoutFingerprint,
      sourceId: info.generation.sourceId,
      upstreamReference: info.generation.upstreamReference,
    };
    const pending = transports.relocate(info.plan, info.generation, new AbortController().signal);
    await expect(transports.control.read(binding, new AbortController().signal)).rejects.toThrow(
      'busy',
    );
    expect(await pending).toBe(true);
    expect(
      await transports.relocate(info.plan, info.generation, new AbortController().signal),
    ).toBe(true);
    await expect(
      transports.relocate(
        { ...info.plan, state: 'uncertain' },
        info.generation,
        new AbortController().signal,
      ),
    ).rejects.toThrow('binding');
    if (!info.generation.cacheObject) throw new Error('Missing fixture identity');
    expect(
      await transports.relocate(
        info.plan,
        { ...info.generation, cacheObject: { ...info.generation.cacheObject, inode: '1' } },
        new AbortController().signal,
      ),
    ).toBe(false);
    const cancelled = new AbortController();
    cancelled.abort();
    await expect(transports.relocate(info.plan, info.generation, cancelled.signal)).rejects.toThrow(
      'unconfirmed',
    );
  } finally {
    child.stdin.end('stop\n');
    const code = await exited;
    clearTimeout(timer);
    expect(code, diagnostics).toBe(0);
  }
  expect(JSON.parse(output.trim().split('\n').at(-1) ?? 'null')).toEqual({
    relocations: 1,
    promotions: 1,
  });
}, 30_000);
