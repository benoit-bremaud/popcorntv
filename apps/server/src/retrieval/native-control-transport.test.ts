import { buildApp } from '../app.js';
import { openDatabase } from '../db/index.js';
import { createTmdbClient } from '../metadata/tmdb-client.js';
import { ProfileRepository } from '../profiles/repository.js';
import { createAccount, testAuthOptions, TEST_PUBLIC_URL } from '../test-fixtures.js';
import { createTranscoder } from '../playback/transcoder.js';
import { MovieRetrievalTargetRepository } from './target-repository.js';
import { parseRetrievalConfig } from './server-config.js';
import { createHmac } from 'node:crypto';
import { spawn } from 'node:child_process';
import { chmod, mkdir, mkdtemp, rm, stat } from 'node:fs/promises';
import { createServer } from 'node:net';
import type { Socket } from 'node:net';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import Database from 'better-sqlite3';
import { drizzle } from 'drizzle-orm/better-sqlite3';
import * as schema from '../db/schema.js';
import { openCacheFiles } from './cache-files.js';
import { CacheRepository } from './cache-repository.js';
import { RetrievalCache } from './cache.js';
import { afterEach, expect, it, vi } from 'vitest';
import {
  createNativeControlTransport,
  createNativeMovieTransports,
} from './native-control-transport.js';
import type { QbittorrentBinding } from './qbittorrent-control.js';
import { QbittorrentControl } from './qbittorrent-control.js';
import type { QbittorrentClientIdentity } from './qbittorrent-control.js';

const key = Buffer.from(Array.from({ length: 32 }, (_, i) => i));
const client = {
  clientId: 'b'.repeat(64),
  installationId: 'a'.repeat(16),
  namespaceId: 'net:[1234]',
  storageId: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
};
const binding: QbittorrentBinding = {
  attemptId: '11111111-1111-4111-8111-111111111111',
  generationId: '22222222-2222-4222-8222-222222222222',
  backend: 'qbittorrent',
  upstreamReference: 'c'.repeat(40),
  sourceId: 'private-source',
  expectedBytes: 4,
  layoutFingerprint: 'd'.repeat(64),
};
const now = 1_000_000;
const signal = () => new AbortController().signal;
const cleanup: Array<() => Promise<void>> = [];
afterEach(async () => {
  for (const close of cleanup.splice(0)) await close();
});

interface Request {
  readonly requestId: string;
  readonly operation: string;
  readonly rate: number | null;
}
function snapshot() {
  return {
    authority: { ...client, observedAtMs: now, vpnReady: true, ratePolicyEnforced: true },
    info: [],
    properties: {},
    files: [],
    pieceHashes: [],
    pieceStates: [],
  };
}

async function fixture(timeoutMs = 1000) {
  const folder = await mkdtemp('/tmp/pctv-native-');
  const path = join(folder, 'control.sock');
  const connections = new Set<Socket>();
  const requests: Request[] = [];
  let answer = (request: Request, socket: Socket) => respond(request, socket);
  function respond(
    request: Request,
    socket: Socket,
    value: unknown = {
      kind: 'snapshot',
      requestId: request.requestId,
      snapshot: snapshot(),
      version: 1,
    },
    corrupt = false,
    extra = false,
  ) {
    const body = Buffer.from(JSON.stringify(value));
    const mac = createHmac('sha256', key)
      .update('pctv-native-response-v1\n' + request.requestId + '\n')
      .update(body)
      .digest();
    if (corrupt) mac[0] = (mac[0] ?? 0) ^ 1;
    const header = Buffer.alloc(4);
    header.writeUInt32BE(body.length);
    socket.end(Buffer.concat([header, body, mac, ...(extra ? [Buffer.from('x')] : [])]));
  }
  const server = createServer({ allowHalfOpen: true }, (socket) => {
    connections.add(socket);
    socket.on('error', () => undefined);
    socket.on('close', () => connections.delete(socket));
    const chunks: Buffer[] = [];
    socket.on('data', (part: Buffer) => chunks.push(part));
    socket.on('end', () => {
      const frame = Buffer.concat(chunks);
      const size = frame.readUInt32BE();
      expect(size).toBeLessThanOrEqual(16 * 1024);
      expect(frame.length).toBe(size + 36);
      const body = frame.subarray(4, -32);
      expect(frame.subarray(-32)).toEqual(
        createHmac('sha256', key).update('pctv-native-request-v1\n').update(body).digest(),
      );
      const value: unknown = JSON.parse(body.toString('utf8'));
      if (
        !value ||
        typeof value !== 'object' ||
        !('requestId' in value) ||
        typeof value.requestId !== 'string' ||
        !('operation' in value) ||
        typeof value.operation !== 'string' ||
        !('rate' in value) ||
        !(value.rate === null || typeof value.rate === 'number')
      )
        throw new Error('Bad test request');
      const request = { requestId: value.requestId, operation: value.operation, rate: value.rate };
      requests.push(request);
      expect(value).toMatchObject({
        binding,
        client,
        issuedAtMs: now,
        validUntilMs: now + 5000,
        version: 1,
      });
      answer(request, socket);
    });
  });
  await new Promise<void>((ready, reject) => {
    server.once('error', reject);
    server.listen(path, ready);
  });
  await chmod(path, 0o600);
  cleanup.push(async () => {
    for (const connection of connections) connection.destroy();
    await new Promise<void>((ready, reject) =>
      server.close((error) => (error ? reject(error) : ready())),
    );
    await rm(folder, { recursive: true, force: true });
  });
  const transport = createNativeControlTransport({
    socketPath: path,
    client,
    credential: { name: 'retrieval-control-test', key, expiresAtMs: now + 60_000 },
    now: () => now,
    timeoutMs,
  });
  return {
    path,
    transport,
    requests,
    respond,
    answer: (handler: typeof answer) => {
      answer = handler;
    },
  };
}

it('authenticates the fixed private read and maps exact control commands', async () => {
  const h = await fixture();
  expect(await h.transport.read(binding, signal())).toMatchObject({
    authority: { ...client, observedAtMs: now },
  });
  await h.transport.post(
    {
      client,
      binding,
      path: '/api/v2/torrents/setDownloadLimit',
      fields: { hashes: binding.upstreamReference, limit: '500' },
    },
    signal(),
  );
  await h.transport.post(
    {
      client,
      binding,
      path: '/api/v2/torrents/start',
      fields: { hashes: binding.upstreamReference },
    },
    signal(),
  );
  expect(h.requests.map(({ operation, rate }) => [operation, rate])).toEqual([
    ['read', null],
    ['set_rate', 500],
    ['start', null],
  ]);
});

it.each(['mac', 'nonce', 'identity', 'stale', 'extra'] as const)(
  'rejects %s response evidence',
  async (kind) => {
    const h = await fixture();
    h.answer((request, socket) => {
      const data = snapshot();
      if (kind === 'identity') data.authority.clientId = 'e'.repeat(64);
      if (kind === 'stale') data.authority.observedAtMs = now - 5001;
      h.respond(
        request,
        socket,
        {
          kind: 'snapshot',
          requestId: kind === 'nonce' ? 'foreign' : request.requestId,
          snapshot: data,
          version: 1,
        },
        kind === 'mac',
        kind === 'extra',
      );
    });
    await expect(h.transport.read(binding, signal())).rejects.toThrow('unconfirmed');
  },
);

it('does not dispatch on pre-cancellation or unsafe socket permissions', async () => {
  const h = await fixture();
  const abort = new AbortController();
  abort.abort();
  await expect(h.transport.read(binding, abort.signal)).rejects.toThrow();
  await chmod(h.path, 0o666);
  await expect(h.transport.read(binding, signal())).rejects.toThrow();
  expect(h.requests).toEqual([]);
});

it('keeps the private slot after cancellation until actual response close', async () => {
  const h = await fixture();
  let entered: () => void = () => undefined;
  let finish: () => void = () => undefined;
  const started = new Promise<void>((ready) => {
    entered = ready;
  });
  h.answer((request, socket) => {
    finish = () => h.respond(request, socket);
    entered();
  });
  const abort = new AbortController();
  let settled = false;
  const operation = h.transport.read(binding, abort.signal).finally(() => {
    settled = true;
  });
  const refused = expect(operation).rejects.toThrow();
  await started;
  abort.abort();
  await Promise.resolve();
  expect(settled).toBe(false);
  await expect(h.transport.read(binding, signal())).rejects.toThrow('busy');
  finish();
  await refused;
});

it('bounds silent replies and refuses malformed framing without retaining the slot', async () => {
  const h = await fixture(1000);
  let entered: () => void = () => undefined;
  const started = new Promise<void>((ready) => {
    entered = ready;
  });
  h.answer(() => entered());
  vi.useFakeTimers();
  try {
    const refused = expect(h.transport.read(binding, signal())).rejects.toThrow();
    await started;
    await vi.advanceTimersByTimeAsync(1000);
    await refused;
  } finally {
    vi.useRealTimers();
  }
  h.answer((_request, socket) => socket.end(Buffer.from([0, 0, 0, 0])));
  await expect(h.transport.read(binding, signal())).rejects.toThrow();
  expect(h.requests).toHaveLength(2);
});

it('returns unavailable only for an authenticated native refusal', async () => {
  const h = await fixture();
  h.answer((request, socket) =>
    h.respond(request, socket, { kind: 'unavailable', requestId: request.requestId, version: 1 }),
  );
  expect(await h.transport.read(binding, signal())).toBeUndefined();
  await expect(
    h.transport.post(
      {
        client,
        binding,
        path: '/api/v2/torrents/start',
        fields: { hashes: binding.upstreamReference },
      },
      signal(),
    ),
  ).rejects.toThrow('unavailable');
});

it('refuses foreign command identity, noncanonical rates and unsupported backends before IO', async () => {
  const h = await fixture();
  for (const limit of ['0', '01', '2147483648'])
    await expect(
      h.transport.post(
        {
          client,
          binding,
          path: '/api/v2/torrents/setDownloadLimit',
          fields: { hashes: binding.upstreamReference, limit },
        },
        signal(),
      ),
    ).rejects.toThrow();
  await expect(
    h.transport.post(
      {
        client: { ...client, clientId: 'e'.repeat(64) },
        binding,
        path: '/api/v2/torrents/start',
        fields: { hashes: binding.upstreamReference },
      },
      signal(),
    ),
  ).rejects.toThrow();
  await expect(
    h.transport.read({ ...binding, backend: 'unsupported' }, signal()),
  ).rejects.toThrow();
  expect(h.requests).toEqual([]);
});

it('joins the actual TypeScript control to the actual Python socket and durable native controller', async () => {
  const root = fileURLToPath(new URL('../../../../', import.meta.url));
  const child = spawn(
    'uv',
    ['run', '--frozen', '--group', 'ci', 'python', 'scripts/tests/native_control_fixture.py'],
    {
      cwd: root,
      shell: false,
      stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONPATH: join(root, 'scripts'), PYTHONDONTWRITEBYTECODE: '1' },
    },
  );
  interface Bootstrap {
    readonly socketPath: string;
    readonly payloadPath: string;
    readonly cacheObject: {
      readonly device: string;
      readonly inode: string;
      readonly birthtimeNs: string;
      readonly directoryInode: string;
      readonly directoryBirthtimeNs: string;
    };
    readonly now: number;
    readonly client: QbittorrentClientIdentity;
    readonly binding: QbittorrentBinding;
  }
  let output = '';
  let diagnostics = 0;
  let diagnosticText = '';
  let ready: (value: Bootstrap) => void = () => undefined;
  let refused: (error: Error) => void = () => undefined;
  let booted = false;
  const bootstrap = new Promise<Bootstrap>((accept, reject) => {
    ready = accept;
    refused = reject;
  });
  const timer = setTimeout(() => {
    refused(new Error('Synthetic native fixture timeout'));
    child.kill('SIGKILL');
  }, 15_000);
  child.stdout.on('data', (part: Buffer) => {
    output += part.toString('utf8');
    if (Buffer.byteLength(output) > 16 * 1024) {
      refused(new Error('Synthetic native fixture output budget'));
      child.kill('SIGKILL');
      return;
    }
    const end = output.indexOf('\n');
    if (!booted && end >= 0) {
      booted = true;
      try {
        ready(JSON.parse(output.slice(0, end)) as Bootstrap);
      } catch {
        refused(new Error('Synthetic native fixture bootstrap invalid'));
        child.kill('SIGKILL');
      }
    }
  });
  child.stderr.on('data', (part: Buffer) => {
    diagnostics += part.length;
    if (diagnostics <= 16 * 1024) diagnosticText += part.toString('utf8');
    if (diagnostics > 16 * 1024) child.kill('SIGKILL');
  });
  const exited = new Promise<number | null>((accept) =>
    child.once('close', (code) => {
      if (!booted) refused(new Error('Synthetic native fixture failed'));
      accept(code);
    }),
  );
  child.on('error', () => refused(new Error('Synthetic native fixture unavailable')));
  child.stdin.on('error', () => undefined);
  try {
    const info = await bootstrap;
    const payload = await stat(info.payloadPath, { bigint: true });
    const folder = await stat(dirname(info.payloadPath), { bigint: true });
    expect(info.cacheObject).toEqual({
      device: payload.dev.toString(),
      inode: payload.ino.toString(),
      birthtimeNs: payload.birthtimeNs.toString(),
      directoryInode: folder.ino.toString(),
      directoryBirthtimeNs: folder.birthtimeNs.toString(),
    });
    const transport = createNativeControlTransport({
      socketPath: info.socketPath,
      client: info.client,
      credential: { name: 'retrieval-control-test', key, expiresAtMs: info.now + 60_000 },
      now: () => info.now,
      timeoutMs: 2000,
    });
    const control = new QbittorrentControl(
      transport,
      info.client,
      { warn: vi.fn() },
      () => info.now,
    );
    const result = await control.apply(
      info.binding,
      { running: true, downloadLimitBytesPerSecond: 500 },
      signal(),
    );
    expect(result).toMatchObject({
      state: 'confirmed',
      observation: { phase: 'running', downloadLimitBytesPerSecond: 500 },
    });
    expect(await control.drain()).toBe(true);
  } finally {
    child.stdin.end('stop\n');
    const code = await exited;
    clearTimeout(timer);
    expect(code, diagnosticText).toBe(0);
  }
  expect(JSON.parse(output.trim().split('\n').at(-1) ?? 'null')).toEqual({
    complete: 2,
    writes: ['control/set_rate', 'control/start'],
  });
}, 30_000);

it.each(['inventory', 'retirement', 'startup'])(
  'checks %s through the native socket and refuses mismatched jobs',
  async (mode) => {
    const root = fileURLToPath(new URL('../../../../', import.meta.url));
    const child = spawn(
      join(root, '.venv/bin/python'),
      ['scripts/tests/native_service_fixture.py', mode],
      {
        cwd: root,
        shell: false,
        stdio: ['ignore', 'pipe', 'inherit'],
        env: { ...process.env, PYTHONPATH: join(root, 'scripts'), PYTHONDONTWRITEBYTECODE: '1' },
      },
    );
    const exited = new Promise<number | null>((resolve) => child.once('close', resolve));
    const timeout = setTimeout(() => child.kill('SIGKILL'), 20000);
    try {
      let line = '';
      for await (const part of child.stdout.iterator({ destroyOnReturn: false })) {
        line += String(part);
        if (line.length > 16384) throw new Error('Invalid service bootstrap');
        if (line.includes('\n')) break;
      }
      const ready = JSON.parse(line) as {
        socket: string;
        request: string;
        payload: string;
        applicationDatabase: string;
        quarantine: string;
      };
      const request = JSON.parse(Buffer.from(ready.request, 'base64').toString('utf8')) as {
        client: QbittorrentClientIdentity;
        binding: QbittorrentBinding;
        issuedAtMs: number;
      };
      const { inventory, retire, observeSource } = createNativeMovieTransports({
        socketPath: ready.socket,
        client: request.client,
        credential: { name: 'inventory-test', key, expiresAtMs: request.issuedAtMs + 60000 },
        now: () => request.issuedAtMs,
      });
      const job = request.binding;
      const selection = {
        sourceId: job.sourceId,
        reference: job.upstreamReference,
        metainfoPath: '/1/download?link=private',
        indexerId: 1,
        expectedBytes: 4,
        seeders: 1,
        originalLanguage: null,
        targetId: 'movie',
        tmdbId: 603,
      };
      if (mode === 'startup') {
        expect(await inventory([], signal())).toBe(true);
        expect(await observeSource(selection, signal())).toMatchObject({
          sourceId: job.sourceId,
          metainfoPath: selection.metainfoPath,
          policyFingerprint: 'e'.repeat(64),
          observedAtMs: request.issuedAtMs,
        });
        await checkStartup(ready.socket, request.client, request.issuedAtMs);
        return;
      }
      expect(await observeSource(selection, signal())).toBeUndefined();
      if (mode === 'retirement') {
        const payload = await stat(ready.payload, { bigint: true });
        const directory = await stat(dirname(ready.payload), { bigint: true });
        const cacheObject = {
          device: String(payload.dev),
          inode: String(payload.ino),
          birthtimeNs: String(payload.birthtimeNs),
          directoryInode: String(directory.ino),
          directoryBirthtimeNs: String(directory.birthtimeNs),
        };
        expect(
          await retire(
            { ...job, cacheObject: { ...cacheObject, inode: String(payload.ino + 1n) } },
            signal(),
          ),
        ).toBeUndefined();
        expect(
          await retire({ ...job, sourceId: 'foreign', cacheObject }, signal()),
        ).toBeUndefined();
        expect(await retire({ ...job, cacheObject }, signal())).toMatchObject({
          ...job,
          transferRemoved: true,
          descriptorsClosed: true,
        });
        expect((await stat(ready.payload, { bigint: true })).ino).toBe(payload.ino);
        const folder = dirname(dirname(ready.payload));
        const files = openCacheFiles(folder, null, 65536, {
          quarantineRoot: ready.quarantine,
          writerRoots: [folder],
        });
        const client = new Database(ready.applicationDatabase, { fileMustExist: true });
        const db = drizzle({ client, schema });
        const repository = new CacheRepository(db, files, () => request.issuedAtMs);
        const cache = new RetrievalCache(
          repository,
          { retire, observe: async () => undefined },
          { warn: vi.fn() },
        );
        try {
          expect(repository.list()).toHaveLength(1);
          expect(db.select().from(schema.retrievalCacheWriters).all()).toHaveLength(1);
          expect(await cache.recover()).toMatchObject({ state: 'reconciled', count: 0 });
          expect(repository.list()).toEqual([]);
          expect(db.select().from(schema.retrievalCacheWriters).all()).toEqual([]);
          expect(db.select().from(schema.retrievalCacheEviction).all()).toEqual([]);
          await expect(stat(ready.payload)).rejects.toMatchObject({ code: 'ENOENT' });
          await expect(stat(join(ready.quarantine, 'pending', 'payload'))).rejects.toMatchObject({
            code: 'ENOENT',
          });
        } finally {
          await cache.stop();
          client.close();
          files.close();
        }
        return;
      }
      expect(await inventory([job], signal())).toBe(true);
      expect(await inventory([], signal())).toBe(false);
      expect(await inventory([{ ...job, expectedBytes: job.expectedBytes + 1 }], signal())).toBe(
        false,
      );
      expect(await inventory([job, job], signal())).toBe(false);
      expect(
        await inventory(
          Array.from({ length: 130 }, () => job),
          signal(),
        ),
      ).toBe(false);
      const abort = new AbortController();
      abort.abort();
      await expect(inventory([job], abort.signal)).rejects.toThrow();
    } finally {
      child.kill('SIGTERM');
      const code = await exited;
      clearTimeout(timeout);
      expect(code).toBe(0);
    }
  },
  25000,
);

async function checkStartup(socketPath: string, identity: QbittorrentClientIdentity, time: number) {
  const root = await mkdtemp('/tmp/pctv-startup-');
  const db = openDatabase(':memory:');
  const clock = vi.spyOn(Date, 'now').mockReturnValue(time);
  let app: Awaited<ReturnType<typeof buildApp>> | undefined;
  try {
    const cacheRoot = join(root, 'cache'),
      quarantineRoot = join(root, 'quarantine'),
      mediaRoot = join(root, 'library');
    for (const dir of [cacheRoot, quarantineRoot, join(quarantineRoot, 'pending'), mediaRoot])
      await mkdir(dir, { mode: 0o700 });
    const files = openCacheFiles(cacheRoot, mediaRoot, 65536);
    const allocation = files.allocationRoot();
    files.close();
    const owner = createAccount(db);
    const profile = new ProfileRepository(db).list(owner.userId)[0];
    if (!profile) throw new Error('Missing fixture profile');
    const allowed = new ProfileRepository(db).create(owner.userId, {
      name: 'Adult',
      avatar: profile.avatar,
    });
    if (!allowed.ok) throw new Error('Missing adult profile');
    const targets = new MovieRetrievalTargetRepository(db);
    const discovery = vi.fn<typeof fetch>().mockRejectedValue(new Error('Offline'));
    const offline = vi.fn<typeof fetch>().mockRejectedValue(new Error('Offline'));
    const config = parseRetrievalConfig(
      JSON.stringify({
        kind: 'popcorntv-server-retrieval-v1',
        socketPath,
        credential: { name: 'inventory-test', key: key.toString('hex'), expiresAtMs: time + 60000 },
        client: identity,
        cacheRoot,
        quarantineRoot,
        writerRoots: [cacheRoot],
        ownerLimitBytes: 1024 ** 3,
        provisioningAllowanceBytes: 65536,
        allocation: {
          ...allocation,
          hardBytes: 1024 ** 3,
          maximumPayloadBytes: 1024 ** 2,
          generationOverheadBytes: 131072,
        },
        adultProfiles: [
          { accountId: owner.userId, profileId: allowed.profile.id, group: 'household' },
        ],
        trackers: ['https://tracker.example/announce'],
        linkBytesPerSecond: 1000000,
        metadataRateBytesPerSecond: 65536,
        apiKeyExpiresAtMs: time + 60000,
        sourcePolicyFingerprint: 'e'.repeat(64),
      }),
    );
    app = await buildApp({
      ...testAuthOptions,
      db,
      version: 'startup-test',
      mediaRoot,
      tmdb: createTmdbClient({ apiKey: 'a'.repeat(32), language: 'fr-FR', fetch: offline }),
      prowlarr: { origin: 'http://127.0.0.1:19696', apiKey: 'b'.repeat(32), fetch: discovery },
      artworkDir: join(root, 'artwork'),
      transcodeDir: join(root, 'hls'),
      probe: async () => ({ durationSec: null, streams: [] }),
      transcoder: createTranscoder('ffmpeg'),
      retrievalConfig: { ...config, ffmpegPath: 'ffmpeg', ffprobePath: 'ffprobe' },
    });
    const reply = await app.inject({
      method: 'POST',
      url: `/profiles/${profile.id}/retrieval/movies/603`,
      headers: { cookie: owner.cookie, origin: TEST_PUBLIC_URL },
      payload: { consumerId: 'sheet_first_movie' },
    });
    expect(reply.statusCode, reply.body).toBe(403);
    expect(discovery).not.toHaveBeenCalled();
    expect(targets.findMovie(603)).toBeUndefined();
    const accepted = await app.inject({
      method: 'POST',
      url: `/profiles/${allowed.profile.id}/retrieval/movies/603`,
      headers: { cookie: owner.cookie, origin: TEST_PUBLIC_URL },
      payload: { consumerId: 'sheet_first_movie' },
    });
    expect(accepted.statusCode, accepted.body).toBe(202);
    expect(targets.findMovie(603)).toBeTruthy();
  } finally {
    clock.mockRestore();
    if (app) await app.close();
    db.$client.close();
    await rm(root, { recursive: true, force: true });
  }
}
