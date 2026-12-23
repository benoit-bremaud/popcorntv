import { createHash, randomUUID } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { eq } from 'drizzle-orm';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { openDatabase } from '../db/index.js';
import type { AppDatabase } from '../db/index.js';
import { preparationTargets, retrievalRateGrants } from '../db/schema.js';
import { SourceSearchRepository } from '../discover/source-search-repository.js';
import { openCacheFiles } from './cache-files.js';
import type { CacheFiles } from './cache-files.js';
import { createMovieRuntime } from './movie-runtime.js';
import type { MovieRuntimeOptions } from './movie-runtime.js';
import type { QbittorrentSnapshot } from './qbittorrent-control.js';
import type { RegistrationPlan } from './registration-repository.js';
import type { SchedulerControl } from './scheduler.js';
import { MovieRetrievalTargetRepository } from './target-repository.js';

type Runtime = Awaited<ReturnType<typeof createMovieRuntime>>;

const TRACKER = 'https://tracker.example/announce';
const TMDB_ID = 603;
const NOW = 1_000_000;
const PIECE = 16_384;
const OVERHEAD = 131_072;
const PAYLOAD = Buffer.from(Array.from({ length: 40_000 }, (_, i) => (i * 7 + 3) % 251));
const HASHES = Array.from({ length: Math.ceil(PAYLOAD.length / PIECE) }, (_, i) =>
  createHash('sha1')
    .update(PAYLOAD.subarray(i * PIECE, (i + 1) * PIECE))
    .digest(),
);
const INFO = Buffer.concat([
  Buffer.from(
    `d6:lengthi${PAYLOAD.length}e4:name9:movie.mp412:piece lengthi${PIECE}e6:pieces${HASHES.length * 20}:`,
  ),
  ...HASHES,
  Buffer.from('e'),
]);
const METAINFO = Buffer.concat([
  Buffer.from(`d8:announce${TRACKER.length}:${TRACKER}4:info`),
  INFO,
  Buffer.from('e'),
]);
const REFERENCE = createHash('sha1').update(INFO).digest('hex');

const cleanups: Array<() => Promise<void> | void> = [];
afterEach(async () => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  for (const cleanup of cleanups.splice(0).reverse()) await cleanup();
});

/** Real SQLite, real owned cache directory and real domain; only the native edges are doubles. */
function environment() {
  const root = mkdtempSync(join(tmpdir(), 'pctv-movie-runtime-'));
  const cacheRoot = join(root, 'cache');
  mkdirSync(cacheRoot, { mode: 0o700 });
  const db: AppDatabase = openDatabase(':memory:');
  const files: CacheFiles = openCacheFiles(cacheRoot, null, 65_536);
  cleanups.push(() => {
    files.close();
    db.$client.close();
    rmSync(root, { recursive: true, force: true });
  });
  const client = {
    installationId: 'a'.repeat(16),
    clientId: 'b'.repeat(64),
    namespaceId: 'net:[1234]',
    storageId: randomUUID(),
  };
  const native = {
    plan: undefined as RegistrationPlan | undefined,
    generation: undefined as string | undefined,
    delivered: 0,
    started: false,
    running: false,
    limit: 1,
    vpnReady: true,
    readable: true,
    failPost: undefined as string | undefined,
    registered: 0,
    posts: [] as string[],
  };
  const snapshot = (): QbittorrentSnapshot => {
    if (!native.plan) throw new Error('Missing native fixture registration');
    const directory = native.generation ?? native.plan.attemptId;
    const received = native.started ? native.delivered : 0;
    return {
      authority: {
        ...client,
        observedAtMs: NOW,
        vpnReady: native.vpnReady,
        ratePolicyEnforced: true,
      },
      info: [
        {
          hash: REFERENCE,
          infohash_v1: REFERENCE,
          infohash_v2: '',
          has_metadata: true,
          content_path: `/data/${directory}/payload`,
          save_path: `/data/${directory}`,
          tags: `pctv-attempt-${native.plan.attemptId}`,
          auto_tmm: false,
          force_start: false,
          seq_dl: true,
          state: native.running ? 'downloading' : 'stoppedDL',
          total_size: PAYLOAD.length,
          dl_limit: native.limit,
          downloaded: received,
          completed: received,
          progress: received / PAYLOAD.length,
        },
      ],
      properties: {
        save_path: `/data/${directory}`,
        total_size: PAYLOAD.length,
        piece_size: PIECE,
        dl_limit: native.limit,
        total_downloaded: received,
      },
      files: [{ index: 0, name: 'payload', size: PAYLOAD.length }],
      pieceHashes: HASHES.map((hash) => hash.toString('hex')),
      pieceStates: HASHES.map((_, i) => (native.started && i * PIECE < native.delivered ? 2 : 0)),
    };
  };
  const logger = { info: vi.fn(), warn: vi.fn() };
  const localStatus = vi.fn<MovieRuntimeOptions['localStatus']>(async () => 'needs_preparation');
  const options: MovieRuntimeOptions = {
    db,
    files,
    client,
    payloadRateCeilingBytesPerSecond: 700_000,
    ownerLimitBytes: 1024 ** 3,
    ffprobePath: 'ffprobe',
    ffmpegPath: 'ffmpeg',
    logger,
    now: () => NOW,
    metadata: { details: async () => Promise.reject(new Error('unused')) },
    authorizedDemand: () => true,
    trackers: () => [TRACKER],
    localStatus,
    metainfo: async () => new Uint8Array(METAINFO),
    register: {
      async registerStopped(value) {
        native.plan = value;
        native.registered += 1;
      },
      async read(value) {
        if (!native.readable || !native.plan || native.plan.attemptId !== value.attemptId)
          return undefined;
        return {
          client: snapshot(),
          proof: {
            ...client,
            attemptId: value.attemptId,
            observedAtMs: NOW,
            payloadWritesBlocked: true,
            dispatcherFinal: true,
            sourcePolicyEnforced: true,
          },
        };
      },
    },
    control: {
      read: async () => (native.readable ? snapshot() : undefined),
      async post(command) {
        native.posts.push(command.path);
        if (native.failPost && command.path.endsWith(native.failPost))
          throw new Error('native write failed');
        if (command.path.endsWith('setDownloadLimit')) native.limit = Number(command.fields.limit);
        else if (command.path.endsWith('/start')) {
          if (!native.generation) throw new Error('Start before relocation');
          writeFileSync(
            join(cacheRoot, native.generation, 'payload'),
            PAYLOAD.subarray(0, native.delivered),
          );
          native.started = true;
          native.running = true;
        } else native.running = false;
      },
    },
    inventory: async () => true,
    allocation: {
      ...files.allocationRoot(),
      storageId: client.storageId,
      hardBytes: 1024 ** 3,
      maximumPayloadBytes: PAYLOAD.length,
      generationOverheadBytes: OVERHEAD,
    },
    relocate: async (_plan, row) => {
      native.generation = row.id;
      return true;
    },
    retire: async () => undefined,
  };
  const start = async (override: Partial<MovieRuntimeOptions> = {}): Promise<Runtime> => {
    const runtime = await createMovieRuntime({ ...options, ...override });
    cleanups.push(async () => {
      await runtime.stop();
    });
    return runtime;
  };
  const target = () => new MovieRetrievalTargetRepository(db).ensureMovie(TMDB_ID);
  const offerSource = () => {
    const search = new SourceSearchRepository(db, () => NOW);
    const lease = search.claim(TMDB_ID);
    if (typeof lease !== 'string') throw new Error('Expected source lease');
    search.finish(TMDB_ID, lease, 'sources_found', [
      {
        reference: REFERENCE,
        metainfoPath: '0123456789abcdef0123456789abcdef',
        indexerId: 1,
        expectedBytes: PAYLOAD.length,
        seeders: 1,
        originalLanguage: 'fr',
      },
    ]);
  };
  return {
    db,
    files,
    cacheRoot,
    client,
    native,
    logger,
    localStatus,
    options,
    start,
    target,
    offerSource,
  };
}

function control(targetId: string, overrides: Partial<SchedulerControl> = {}): SchedulerControl {
  return {
    targetId,
    token: 'token-1',
    running: true,
    intent: 'prefetch',
    goal: 'complete',
    downloadLimitBytesPerSecond: 500_000,
    seekOffsets: [],
    lastSheetOpenedAt: null,
    ...overrides,
  };
}

const IDLE = {
  running: false,
  downloadLimitBytesPerSecond: 0,
  failure: 'source',
  complete: false,
  startBufferFull: false,
  favouriteThirdFull: false,
  searchComplete: false,
  readySeekOffsets: [],
};

describe('createMovieRuntime composition', () => {
  it('starts an empty runtime with the default clock and stops cleanly', async () => {
    const env = environment();
    const withoutClock: MovieRuntimeOptions = { ...env.options, now: undefined };
    const runtime = await createMovieRuntime(withoutClock);

    await expect(runtime.drainMedia()).resolves.toBeUndefined();
    await expect(runtime.stop()).resolves.toBe(true);
    expect(runtime.playback.files).toBe(env.files);
    expect(typeof runtime.playback.inspect).toBe('function');
  });

  it('refuses an allocation profile that does not match the owned storage', async () => {
    const env = environment();

    await expect(
      createMovieRuntime({
        ...env.options,
        allocation: { ...env.options.allocation, storageId: randomUUID() },
      }),
    ).rejects.toThrow('Unqualified cache allocation profile');
  });

  it('refuses a hard allocation above the owner limit', async () => {
    const env = environment();

    await expect(
      createMovieRuntime({ ...env.options, ownerLimitBytes: 1024 ** 2 }),
    ).rejects.toThrow('Unqualified cache allocation profile');
  });

  it('is not affected by later mutation of the caller allocation object', async () => {
    const env = environment();
    const allocation = { ...env.options.allocation };
    const runtime = await createMovieRuntime({ ...env.options, allocation });
    cleanups.push(async () => {
      await runtime.stop();
    });
    allocation.hardBytes = 1;

    expect(await runtime.stop()).toBe(true);
  });
});

describe('local status gate before source preparation', () => {
  it.each([
    ['unresolved', null],
    ['already_playable', NOW + 60_000],
  ] as const)('%s evidence never registers a source', async (status, validUntil) => {
    const env = environment();
    env.localStatus.mockResolvedValue(status);
    env.offerSource();
    const targetId = env.target();
    const runtime = await env.start();

    const [reply] = await runtime.engine.apply([control(targetId)], new AbortController().signal);

    expect(reply?.observation).toEqual({ targetId, ...IDLE });
    expect(env.native.registered).toBe(0);
    const row = env.db
      .select()
      .from(preparationTargets)
      .where(eq(preparationTargets.id, targetId))
      .get();
    expect(row?.resolution).toBe(status);
    expect(row?.validUntilMs).toBe(validUntil);
    expect(env.localStatus).toHaveBeenCalledWith(TMDB_ID, expect.any(AbortSignal));
  });

  it('does nothing when the title needs preparation but no source is known', async () => {
    const env = environment();
    const targetId = env.target();
    const runtime = await env.start();

    const [reply] = await runtime.engine.apply([control(targetId)], new AbortController().signal);

    expect(reply?.observation).toEqual({ targetId, ...IDLE });
    expect(env.native.registered).toBe(0);
  });

  it('does not probe the local library for a pause request', async () => {
    const env = environment();
    const targetId = env.target();
    const runtime = await env.start();

    await runtime.engine.apply(
      [control(targetId, { running: false, downloadLimitBytesPerSecond: 0 })],
      new AbortController().signal,
    );

    expect(env.localStatus).not.toHaveBeenCalled();
  });

  it('surfaces a failing local probe and leaves the engine usable', async () => {
    const env = environment();
    env.offerSource();
    const targetId = env.target();
    env.localStatus.mockRejectedValueOnce(new Error('library probe failed'));
    const runtime = await env.start();

    await expect(
      runtime.engine.apply([control(targetId)], new AbortController().signal),
    ).rejects.toThrow('library probe failed');
    expect(env.native.registered).toBe(0);

    const [retry] = await runtime.engine.apply([control(targetId)], new AbortController().signal);
    expect(retry?.observation.running).toBe(true);
  });
});

describe('retrieval journey through the real domain', () => {
  it('registers, relocates and starts a source, then reports verified progress', async () => {
    const env = environment();
    env.native.delivered = 2 * PIECE;
    env.offerSource();
    const targetId = env.target();
    const runtime = await env.start();

    const [reply] = await runtime.engine.apply([control(targetId)], new AbortController().signal);

    expect(env.native.registered).toBe(1);
    expect(env.native.posts).toEqual([
      '/api/v2/torrents/setDownloadLimit',
      '/api/v2/torrents/start',
    ]);
    expect(reply?.observation).toMatchObject({
      targetId,
      running: true,
      failure: null,
      complete: false,
      // The startup budget is the whole file: early captions never stop the fetch.
      startBufferFull: false,
      favouriteThirdFull: true,
      readySeekOffsets: [],
    });
    expect(runtime.playback.repository.list()).toHaveLength(1);
  });

  it('reports a complete, buffered movie once every piece is verified', async () => {
    const env = environment();
    env.native.delivered = PAYLOAD.length;
    env.offerSource();
    const targetId = env.target();
    const runtime = await env.start();

    const [reply] = await runtime.engine.apply([control(targetId)], new AbortController().signal);

    expect(reply?.observation).toMatchObject({
      complete: true,
      startBufferFull: true,
      readySeekOffsets: [0],
    });
  });

  it('keeps the file as a single generation when the same title is applied again', async () => {
    const env = environment();
    env.native.delivered = PAYLOAD.length;
    env.offerSource();
    const targetId = env.target();
    const runtime = await env.start();

    await runtime.engine.apply([control(targetId)], new AbortController().signal);
    await runtime.engine.apply([control(targetId)], new AbortController().signal);

    expect(env.native.registered).toBe(1);
    expect(runtime.playback.repository.list()).toHaveLength(1);
  });

  it('refuses to start a transfer while the VPN is not ready', async () => {
    const env = environment();
    env.native.delivered = PAYLOAD.length;
    env.native.vpnReady = false;
    env.offerSource();
    const targetId = env.target();
    const runtime = await env.start();

    await expect(
      runtime.engine.apply([control(targetId)], new AbortController().signal),
    ).rejects.toThrow('Source registration remains unconfirmed');
    expect(env.native.posts).not.toContain('/api/v2/torrents/start');
  });
});

describe('restart recovery of retained generations', () => {
  async function lostStartReply({ confirmPause = true, stopDelayMs = 0 }) {
    const env = environment();
    const files = openCacheFiles(env.cacheRoot, null, 65_536, undefined, {
      readonlyPayloads: true,
    });
    cleanups.push(() => files.close());
    env.native.delivered = PIECE;
    env.offerSource();
    const targetId = env.target();
    const events: string[] = [];
    const createPayload = vi.fn<NonNullable<MovieRuntimeOptions['createPayload']>>(async (row) =>
      env.files.create(row.id),
    );
    const options: Partial<MovieRuntimeOptions> = {
      files,
      createPayload,
      control: {
        async post(command, signal) {
          await env.options.control.post(command, signal);
          if (command.path.endsWith('/start')) throw new Error('Lost start reply');
          if (command.path.endsWith('/stop')) {
            events.push('stop');
            if (stopDelayMs) await new Promise((resolve) => setTimeout(resolve, stopDelayMs));
            env.native.readable = confirmPause;
          }
        },
        async read(binding, signal) {
          const snapshot = await env.options.control.read(binding, signal);
          if (events.at(-1) === 'stop' && snapshot && !env.native.running) events.push('paused');
          return snapshot;
        },
      },
      async relocate(plan, row, signal) {
        events.push('relocate');
        return env.options.relocate(plan, row, signal);
      },
    };
    const first = await env.start(options);
    await expect(
      first.engine.apply([control(targetId)], new AbortController().signal),
    ).rejects.toThrow('Owned transfer control unconfirmed');
    const original = first.playback.repository.list()[0]!;
    expect(original.cacheObject).not.toBeNull();
    expect(env.db.select().from(retrievalRateGrants).get()).toMatchObject({
      generationId: original.id,
      state: 'pending',
    });
    expect(await first.stop()).toBe(false);
    expect(env.native.running).toBe(true);

    return { env, options, original, events, createPayload };
  }

  it('allows a slow stop after a lost start reply before revalidating the read-only payload', async () => {
    const { env, options, original, events, createPayload } = await lostStartReply({
      stopDelayMs: 12_000,
    });
    vi.useFakeTimers();
    vi.spyOn(AbortSignal, 'timeout').mockImplementation((ms) => {
      const controller = new AbortController();
      setTimeout(() => controller.abort(), ms);
      return controller.signal;
    });
    const recovery = env.start(options);
    await vi.advanceTimersByTimeAsync(10_001);
    expect(events).toEqual(['relocate', 'stop']);
    await vi.advanceTimersByTimeAsync(2_000);
    const restarted = await recovery;
    expect(events).toEqual(['relocate', 'stop', 'paused', 'relocate']);
    expect(env.native.running).toBe(false);
    expect(env.db.select().from(retrievalRateGrants).all()).toEqual([]);
    expect(restarted.playback.repository.list()).toMatchObject([
      {
        id: original.id,
        cacheObject: original.cacheObject,
        verifiedRanges: [{ start: 0, end: PIECE }],
      },
    ]);
    expect(env.native.registered).toBe(1);
    expect(createPayload).toHaveBeenCalledOnce();
  });

  it('retains the pending grant and blocks relocation without a paused readback', async () => {
    const { env, options, events } = await lostStartReply({ confirmPause: false });
    const pending = env.db.select().from(retrievalRateGrants).get();
    await expect(env.start(options)).rejects.toThrow('Movie cache recovery unconfirmed');
    expect(events).toEqual(['relocate', 'stop']);
    expect(env.db.select().from(retrievalRateGrants).get()).toEqual(pending);
  });

  async function retained() {
    const env = environment();
    env.native.delivered = PAYLOAD.length;
    env.offerSource();
    const targetId = env.target();
    const first = await env.start();
    await first.engine.apply([control(targetId)], new AbortController().signal);
    await first.stop();
    return env;
  }

  it('reconciles a retained generation confirmed by the native client', async () => {
    const env = await retained();

    const second = await env.start();

    expect(second.playback.repository.list()).toHaveLength(1);
  });

  it('refuses to start while the native client cannot confirm a retained generation', async () => {
    const env = await retained();
    env.native.readable = false;

    await expect(env.start()).rejects.toThrow('Movie cache recovery unconfirmed');
  });

  it('refuses a retained generation reserved below the qualified physical reservation', async () => {
    const env = await retained();

    await expect(
      env.start({
        allocation: { ...env.options.allocation, generationOverheadBytes: OVERHEAD * 2 },
      }),
    ).rejects.toThrow('Movie cache recovery unconfirmed');
  });
});

describe('stop', () => {
  it('reports an unconfirmed drain when a native write was left uncertain', async () => {
    const env = environment();
    env.native.delivered = PAYLOAD.length;
    env.native.failPost = 'setDownloadLimit';
    env.offerSource();
    const targetId = env.target();
    const runtime = await env.start();

    await expect(
      runtime.engine.apply([control(targetId)], new AbortController().signal),
    ).rejects.toThrow('Owned transfer control unconfirmed');

    expect(await runtime.stop()).toBe(false);
  });

  it('is repeatable once everything has drained', async () => {
    const env = environment();
    const runtime = await env.start();

    expect(await runtime.stop()).toBe(true);
    expect(await runtime.stop()).toBe(true);
  });
});
