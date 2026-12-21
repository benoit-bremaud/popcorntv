import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { createNativeMovieTransports } from './native-control-transport.js';
import Database from 'better-sqlite3';
import { drizzle } from 'drizzle-orm/better-sqlite3';
import * as schema from '../db/schema.js';
import { RateGrantRepository } from './rate-grant-repository.js';
import { QbittorrentControl } from './qbittorrent-control.js';
import type { QbittorrentBinding, QbittorrentClientIdentity } from './qbittorrent-control.js';
import type { SchedulerControl } from './scheduler.js';

it('publishes actual application grants consumed by Python before exact native rate/start/stop', async () => {
  const root = fileURLToPath(new URL('../../../../', import.meta.url));
  const child = spawn(
    'uv',
    [
      'run',
      '--frozen',
      '--group',
      'ci',
      'python',
      'scripts/tests/native_control_fixture.py',
      '--rate-grant',
    ],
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
    readonly client: QbittorrentClientIdentity;
    readonly binding: QbittorrentBinding;
    readonly applicationDatabase: string;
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
    refused(new Error('Synthetic rate grant timeout'));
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
      if (!booted) refused(new Error('Synthetic rate grant unavailable'));
      accept(code);
    }),
  );
  child.on('error', () => refused(new Error('Synthetic rate grant unavailable')));
  child.stdin.on('error', () => undefined);
  try {
    const info = await bootstrap;
    const transports = createNativeMovieTransports({
      socketPath: info.socketPath,
      client: info.client,
      credential: {
        name: 'retrieval-control-test',
        key: Uint8Array.from({ length: 32 }, (_, index) => index),
        expiresAtMs: info.now + 60_000,
      },
      now: () => info.now,
      timeoutMs: 2000,
    });
    const client = new Database(info.applicationDatabase);
    // The actor applied the actual SQL migrations; connect to its live WAL without migrating again.
    const db = drizzle({ client, schema });
    const control = new QbittorrentControl(
      transports.control,
      info.client,
      { warn: () => undefined },
      () => info.now,
    );
    try {
      const row = db.select().from(schema.retrievalCacheGenerations).get();
      const attempt = db.select().from(schema.preparationAttempts).get();
      if (!row || !attempt) throw new Error('Missing actual fixture source');
      const grant: SchedulerControl = {
        targetId: attempt.targetId,
        token: 'test-grant',
        running: true,
        intent: 'prefetch',
        goal: 'start_buffer',
        seekOffsets: [],
        lastSheetOpenedAt: info.now,
        downloadLimitBytesPerSecond: 500,
      };
      const grants = new RateGrantRepository(
        db,
        () => true,
        1000,
        () => info.now,
      );
      const previous = await control.observe(info.binding, new AbortController().signal);
      if (previous.state !== 'confirmed') throw new Error('Missing native readback');
      expect(grants.publish(row, grant, previous.observation)).toBe(true);
      const started = await control.apply(info.binding, {
        running: true,
        downloadLimitBytesPerSecond: 500,
      });
      expect(started.state).toBe('confirmed');
      if (started.state !== 'confirmed') throw new Error('Native start unavailable');
      expect(grants.settle(row, grant, started.observation)).toBe(true);
      expect(grants.renew([{ row, control: grant }])).toBe(true);
      const stop = { ...grant, running: false };
      expect(grants.publish(row, stop, started.observation)).toBe(true);
      const stopped = await control.apply(info.binding, {
        running: false,
        downloadLimitBytesPerSecond: 0,
      });
      if (stopped.state !== 'confirmed') throw new Error('Native stop unavailable');
      expect(grants.settle(row, stop, stopped.observation)).toBe(true);
      expect(db.select().from(schema.retrievalRateGrants).all()).toEqual([]);
    } finally {
      await control.drain();
      client.close();
    }
  } finally {
    child.stdin.end('stop\n');
    const code = await exited;
    clearTimeout(timer);
    expect(code, diagnostics).toBe(0);
  }
  expect(JSON.parse(output.trim().split('\n').at(-1) ?? 'null')).toEqual({
    complete: 3,
    writes: ['control/set_rate', 'control/start', 'control/stop'],
  });
}, 30_000);
