import { chmod, mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createServer, type Server } from 'node:net';
import { join } from 'node:path';
import type { FastifyInstance } from 'fastify';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { buildApp, type AppOptions } from '../app.js';
import { openDatabase, type AppDatabase } from '../db/index.js';
import { libraries, media } from '../db/schema.js';
import { loggerOptions } from '../logging.js';
import { createTmdbClient } from '../metadata/tmdb-client.js';
import { ProfileRepository } from '../profiles/repository.js';
import {
  createAccount,
  testAuthOptions,
  TEST_PUBLIC_URL,
  type TestAccount,
} from '../test-fixtures.js';
import { openCacheFiles } from './cache-files.js';
import type { NativeSearchTransport } from './native-search-transport.js';
import type { ServerRetrieval } from './server-runtime.js';

const LIBRARY = '0b9f6b0e-4c7e-4b1f-9a53-1f0c7d2e8a01';
const FILM = '0b9f6b0e-4c7e-4b1f-9a53-1f0c7d2e8a02';

/** Issue #579: an enabled retrieval that cannot start never takes the local library down. */
describe('the library without its retrieval', () => {
  let root: string;
  let db: AppDatabase;
  let owner: TestAccount;
  let profileId: string;
  let engine: Server;
  let connections: number;
  let lines: Record<string, unknown>[];
  let app: FastifyInstance | undefined;
  const relay = {
    listIndexers: vi.fn<NativeSearchTransport['listIndexers']>(),
    search: vi.fn<NativeSearchTransport['search']>(),
    readMetainfo: vi.fn<NativeSearchTransport['readMetainfo']>(),
  };

  beforeEach(async () => {
    // A short root: a Unix socket path holds about 100 characters.
    root = await mkdtemp('/tmp/pctv-off-');
    for (const name of ['cache', 'library', 'artwork', 'hls'])
      await mkdir(join(root, name), { mode: 0o700 });
    await writeFile(join(root, 'library', 'film.mp4'), 'local film');
    db = openDatabase(':memory:');
    owner = createAccount(db);
    profileId = new ProfileRepository(db).list(owner.userId)[0]!.id;
    db.insert(libraries)
      .values({
        id: LIBRARY,
        name: 'Films',
        rootPath: join(root, 'library'),
        kind: 'films',
        createdAt: 'now',
      })
      .run();
    db.insert(media)
      .values({
        id: FILM,
        libraryId: LIBRARY,
        kind: 'film',
        title: 'Film',
        filePath: join(root, 'library', 'film.mp4'),
      })
      .run();
    connections = 0;
    lines = [];
    engine = createServer((socket) => {
      connections += 1;
      socket.destroy();
    });
    await new Promise<void>((resolve) => engine.listen(join(root, 'control.sock'), resolve));
    await chmod(join(root, 'control.sock'), 0o600);
  });

  afterEach(async () => {
    await app?.close();
    app = undefined;
    await new Promise((resolve) => engine.close(resolve));
    db.$client.close();
    await rm(root, { recursive: true, force: true });
    vi.resetAllMocks();
  });

  const config = (patch: Partial<ServerRetrieval> = {}): ServerRetrieval => ({
    kind: 'popcorntv-server-retrieval-v1',
    socketPath: join(root, 'control.sock'),
    credential: {
      name: 'retrieval-control',
      key: 'a'.repeat(64),
      expiresAtMs: Date.now() + 60_000,
    },
    searchCredential: {
      name: 'retrieval-search',
      key: 'b'.repeat(64),
      expiresAtMs: Date.now() + 60_000,
    },
    client: {
      installationId: 'c'.repeat(16),
      clientId: 'd'.repeat(64),
      storageId: '6f1c2a4e-1b2d-4c3e-8f4a-5b6c7d8e9f01',
      namespaceId: 'net:[4026531840]',
    },
    cacheRoot: join(root, 'cache'),
    writerRoots: [join(root, 'cache')],
    ownerLimitBytes: 1024 ** 3,
    provisioningAllowanceBytes: 65536,
    allocation: {
      device: '2049',
      inode: '12',
      blockBytes: 4096,
      hardBytes: 1024 ** 3,
      maximumPayloadBytes: 1024 ** 2,
      generationOverheadBytes: 131072,
    },
    adultProfiles: [{ accountId: owner.userId, profileId, group: 'household' }],
    trackers: ['https://tracker.example/announce'],
    linkBytesPerSecond: 1_000_000,
    ffmpegPath: 'ffmpeg',
    ffprobePath: 'ffprobe',
    ...patch,
  });

  async function start(patch: Partial<AppOptions>): Promise<FastifyInstance> {
    app = await buildApp({
      ...testAuthOptions,
      db,
      version: 'test',
      mediaRoot: join(root, 'library'),
      tmdb: createTmdbClient({
        apiKey: 'k'.repeat(32),
        language: 'fr-FR',
        fetch: vi.fn<typeof fetch>().mockRejectedValue(new Error('Offline')),
      }),
      search: relay,
      artworkDir: join(root, 'artwork'),
      transcodeDir: join(root, 'hls'),
      probe: async () => ({ durationSec: null, streams: [] }),
      transcoder: () => {
        throw new Error('FFmpeg is not used by this suite');
      },
      logger: {
        ...loggerOptions('info'),
        stream: { write: (line: string) => void lines.push(JSON.parse(line)) },
      },
      ...patch,
    });
    await app.ready();
    return app;
  }

  const headers = () => ({ cookie: owner.cookie, origin: TEST_PUBLIC_URL });

  async function expectOnlyTheLibrary(
    running: FastifyInstance,
    reason: string,
    step?: string,
  ): Promise<void> {
    const seen = connections;
    const list = await running.inject({ url: `/libraries/${LIBRARY}/media`, headers: headers() });
    expect(list.statusCode, list.body).toBe(200);
    const film = await running.inject({ url: `/media/${FILM}/file`, headers: headers() });
    expect([film.statusCode, film.body]).toEqual([200, 'local film']);

    const base = `/profiles/${profileId}/retrieval`;
    const queue = { state: 'unavailable', reason: 'startup_refused', retryAtMs: null };
    const playback = { state: 'unavailable', fillRatio: 0, retryAtMs: null };
    const consumer = { consumerId: 'sheet_1' };
    for (const [method, path, payload, expected] of [
      ['POST', '/movies/603', consumer, queue],
      ['POST', '/movies/603/play-intent', consumer, queue],
      ['GET', '/consumers/sheet_1', undefined, queue],
      ['POST', '/consumers/sheet_1/retry', undefined, queue],
      ['DELETE', '/consumers/sheet_1', undefined, queue],
      ['GET', '/movies/603/readiness', undefined, playback],
      ['POST', '/movies/603/playback', {}, playback],
      ['GET', '/movies/603/search', undefined, { error: 'internal' }],
      ['POST', '/movies/603/search', undefined, { error: 'internal' }],
    ] as const) {
      const reply = await running.inject({
        method,
        url: base + path,
        headers: headers(),
        ...(payload ? { payload } : {}),
      });
      expect([path, reply.statusCode, reply.json()]).toEqual([path, 503, expected]);
    }

    // No lease can exist, so its renewal keeps its usual answer.
    const heartbeat = await running.inject({
      method: 'POST',
      url: `${base}/consumers/sheet_1/heartbeat`,
      headers: headers(),
    });
    expect(heartbeat.statusCode).toBe(404);

    expect(connections).toBe(seen);
    for (const call of Object.values(relay)) expect(call).not.toHaveBeenCalled();
    expect(db.$client.prepare('SELECT count(*) AS n FROM preparation_demands').get()).toEqual({
      n: 0,
    });
    const off = lines.filter((line) => line['event'] === 'retrieval.runtime.unavailable');
    expect(off.map((line) => [line['level'], line['reason'], line['step']])).toEqual([
      [50, reason, step],
    ]);
    expect(JSON.stringify(off)).not.toMatch(/a{64}|b{64}|pctv-off|\.sock/);
  }

  it.each(['configuration_missing', 'configuration_refused'] as const)(
    'starts when the configuration gives %s',
    async (reason) => {
      await expectOnlyTheLibrary(
        await start({ retrievalOff: reason, retrievalConfig: null, search: null }),
        reason,
      );
      expect(connections).toBe(0);
    },
  );

  it('starts when the storage of the films is absent', async () => {
    const absent = join(root, 'absent');
    await expectOnlyTheLibrary(
      await start({ retrievalConfig: config({ cacheRoot: absent, writerRoots: [absent] }) }),
      'startup_failed',
      'storage',
    );
  });

  it('starts when the control credential has expired', async () => {
    const credential = { ...config().credential, expiresAtMs: Date.now() - 1 };
    await expectOnlyTheLibrary(
      await start({ retrievalConfig: config({ credential }) }),
      'startup_failed',
      'credential',
    );
    expect(connections).toBe(0);
  });

  it('starts when metadata is not configured', async () => {
    await expectOnlyTheLibrary(
      await start({ retrievalConfig: config(), tmdb: null }),
      'startup_failed',
      'metadata',
    );
  });

  /** The storage passes every server check, so the start really reaches the engine. */
  const realStorage = (): Partial<ServerRetrieval> => {
    const files = openCacheFiles(join(root, 'cache'), join(root, 'library'), 65536);
    const allocation = { ...config().allocation, ...files.allocationRoot() };
    files.close();
    return { allocation };
  };

  it('starts when the engine hangs up, and never calls it again', async () => {
    await expectOnlyTheLibrary(
      await start({ retrievalConfig: config(realStorage()) }),
      'startup_failed',
      'engine',
    );
    expect(connections).toBeGreaterThan(0);
  });

  it('stops cleanly after a refused start', async () => {
    const running = await start({ retrievalConfig: config(realStorage()) });
    app = undefined;
    await expect(running.close()).resolves.toBeUndefined();
    expect(lines.map((line) => line['event'])).not.toContain(
      'retrieval.runtime.shutdown_unconfirmed',
    );
  });

  it('still refuses two retrieval definitions, which is a programming mistake', async () => {
    await expect(
      start({
        retrievalConfig: config(),
        retrieval: { engine: { inspect: vi.fn(), apply: vi.fn() }, authorize: () => undefined },
      }),
    ).rejects.toThrow('Ambiguous retrieval configuration');
  });
});
