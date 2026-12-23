import { createHash } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';
import { openDatabase } from '../db/index.js';
import {
  movieSourceSearches,
  retrievalCachePins,
  retrievalCacheRuntime,
  retrievalCacheWriters,
  retrievalRegistrations,
  retrievalRateGrants,
} from '../db/schema.js';
import { PreparationRequestRepository } from '../discover/preparation-request-repository.js';
import { SourceSearchRepository } from '../discover/source-search-repository.js';
import { openCacheFiles } from './cache-files.js';
import { CacheRepository } from './cache-repository.js';
import { RetrievalCache } from './cache.js';
import { QbittorrentControl } from './qbittorrent-control.js';
import type { QbittorrentControlTransport, QbittorrentSnapshot } from './qbittorrent-control.js';
import { QbittorrentRegistration } from './qbittorrent-registration.js';
import { RegistrationRepository } from './registration-repository.js';
import { DEFAULT_SCHEDULER_SETTINGS, RetrievalScheduler } from './scheduler.js';
import type { SchedulerControl } from './scheduler.js';
import { RateGrantRepository } from './rate-grant-repository.js';
import { MovieRetrievalEngine } from './source-engine.js';
import type { MovieRetrievalEngineOptions } from './source-engine.js';
import type { SelectedMetainfoReader } from './source-preparation.js';
import { MovieSourcePreparation } from './source-preparation.js';
import { MovieRetrievalTargetRepository } from './target-repository.js';

const tracker = 'https://tracker.example/announce';
const hashes = ['abcd', 'efgh'].map((bytes) => createHash('sha1').update(bytes).digest());
const info = Buffer.concat([
  Buffer.from('d6:lengthi8e4:name9:movie.mp412:piece lengthi4e6:pieces40:'),
  ...hashes,
  Buffer.from('e'),
]);
const metainfo = Buffer.concat([
  Buffer.from(`d8:announce${tracker.length}:${tracker}4:info`),
  info,
  Buffer.from('e'),
]);
const reference = createHash('sha1').update(info).digest('hex');
const client = {
  installationId: 'private-installation',
  clientId: 'client',
  namespaceId: 'namespace',
  storageId: 'storage',
};
const signal = () => new AbortController().signal;
const cleanup: Array<() => Promise<void>> = [];
afterEach(async () => {
  for (const close of cleanup.splice(0)) await close();
});

function fixture(loseCreation: false | 'directory' | 'receipt' = false) {
  const folder = mkdtempSync(join(tmpdir(), 'popcorntv-source-engine-'));
  const root = join(folder, 'cache');
  const quarantine = join(folder, 'quarantine');
  mkdirSync(root);
  mkdirSync(quarantine, { mode: 0o700 });
  mkdirSync(join(quarantine, 'pending'), { mode: 0o700 });
  const files = openCacheFiles(root, null, 65_536, {
    quarantineRoot: quarantine,
    writerRoots: [root],
  });
  const db = openDatabase(':memory:');
  const now = 1_000_000;
  const logger = { warn: vi.fn() };
  const targets = new MovieRetrievalTargetRepository(db);
  const targetId = targets.ensureMovie(1);
  new PreparationRequestRepository(db, { now: () => new Date(now) }).resolveLocal(
    targetId,
    'needs_preparation',
    new Date(now + 60_000),
  );
  const registrations = new RegistrationRepository(
    db,
    () => true,
    () => now,
  );
  const searches = new SourceSearchRepository(db, () => now);
  const search = searches.claim(1);
  if (typeof search !== 'string') throw new Error('Missing fixture search lease');
  searches.finish(1, search, 'sources_found', [
    { reference, expectedBytes: 8, indexerId: 1, seeders: 10, originalLanguage: 'fr' },
  ]);
  let directory: string | undefined;
  let phase = 'stoppedDL';
  let limit = 1;
  let hints: number[] = [];
  let vpn = true;
  const events: string[] = [];
  const snapshot = (attemptId: string): QbittorrentSnapshot => ({
    authority: { ...client, observedAtMs: now, vpnReady: vpn, ratePolicyEnforced: true },
    info: [
      {
        hash: reference,
        infohash_v1: reference,
        infohash_v2: '',
        has_metadata: true,
        content_path: `/data/${directory}/payload`,
        save_path: `/data/${directory}`,
        auto_tmm: false,
        force_start: false,
        seq_dl: true,
        tags: `pctv-attempt-${attemptId}`,
        total_size: 8,
        state: phase,
        dl_limit: limit,
        downloaded: 0,
        completed: 0,
        progress: 0,
      },
    ],
    properties: {
      save_path: `/data/${directory}`,
      total_size: 8,
      piece_size: 4,
      dl_limit: limit,
      total_downloaded: 0,
    },
    files: [{ index: 0, name: 'payload', size: 8 }],
    pieceHashes: hashes.map((hash) => hash.toString('hex')),
    pieceStates: [0, 1].map((index) => (hints.includes(index) ? 2 : 0)),
  });
  const registration = new QbittorrentRegistration(
    registrations,
    {
      async registerStopped(plan, bytes, permit) {
        expect(permit()).toBe(true);
        expect(Buffer.from(bytes)).toEqual(
          Buffer.concat([
            Buffer.from(
              `d8:announce${tracker.length}:${tracker}13:announce-listll${tracker.length}:${tracker}ee4:info`,
            ),
            info,
            Buffer.from('e'),
          ]),
        );
        directory = plan.attemptId;
        events.push('registered');
      },
      async read(plan) {
        return {
          client: snapshot(plan.attemptId),
          proof: {
            ...client,
            attemptId: plan.attemptId,
            observedAtMs: now,
            payloadWritesBlocked: true,
            dispatcherFinal: true,
            sourcePolicyEnforced: true,
          },
        };
      },
    },
    client,
    () => [tracker],
    () => true,
    logger,
    () => now,
  );
  const metadata = vi.fn<SelectedMetainfoReader>(async () => new Uint8Array(metainfo));
  const sources = new MovieSourcePreparation(
    searches,
    targets,
    registrations,
    registration,
    metadata,
    logger,
  );
  const post = vi.fn<QbittorrentControlTransport['post']>(async (command) => {
    expect(command.fields.hashes).toBe(reference);
    if (command.path.endsWith('setDownloadLimit')) {
      limit = Number(command.fields.limit);
      events.push('rate');
    } else if (command.path.endsWith('/start')) {
      expect(limit).toBeGreaterThan(1);
      phase = 'downloading';
      events.push('start');
    } else {
      phase = 'stoppedDL';
      events.push('stop');
    }
  });
  const control = new QbittorrentControl(
    { read: async (binding) => snapshot(binding.attemptId), post },
    client,
    logger,
    () => now,
  );
  const view = loseCreation
    ? openCacheFiles(root, null, 65_536, undefined, { readonlyPayloads: true })
    : files;
  const repository = new CacheRepository(db, view, () => now);
  let receipt: ReturnType<typeof files.create> | undefined;
  const makeCache = () =>
    new RetrievalCache(
      repository,
      {
        async createPayload(row) {
          if (loseCreation === 'directory') {
            const folder = join(root, row.id);
            if (!events.includes('created')) {
              mkdirSync(folder, { mode: 0o700 });
              events.push('created');
              return undefined;
            }
            writeFileSync(join(folder, 'payload'), '', { flag: 'wx', mode: 0o600 });
            const { dev, ino } = statSync(join(folder, 'payload'), { bigint: true });
            events.push('replayed');
            return {
              device: String(dev),
              inode: String(ino),
              directoryInode: String(statSync(folder, { bigint: true }).ino),
            };
          }
          if (receipt) {
            events.push('replayed');
            return receipt;
          }
          receipt = files.create(row.id);
          events.push('created');
          return undefined;
        },
        async observe(binding, bounded) {
          const row = repository.list().find((candidate) => candidate.id === binding.generationId);
          if (!row) return undefined;
          const result = await control.observe(
            {
              ...binding,
              expectedBytes: row.expectedBytes,
              layoutFingerprint: row.layoutFingerprint,
            },
            bounded,
          );
          return result.state === 'confirmed'
            ? {
                ...binding,
                vpnReady: result.observation.vpnReady,
                layout: result.observation.layout,
                completedPieces: result.observation.completedPieces,
              }
            : undefined;
        },
        async retire() {
          return undefined;
        },
      },
      logger,
    );
  const cache = makeCache();
  const relocate = vi.fn<MovieRetrievalEngineOptions['relocate']>(async (plan, row) => {
    expect(plan.state).toBe('accepted');
    expect(db.select().from(retrievalCachePins).all()).toMatchObject([{ generationId: row.id }]);
    expect(row.lastPlayedAt).toBeNull();
    directory = row.id;
    events.push('relocated');
    return true;
  });
  const inventory = vi.fn<MovieRetrievalEngineOptions['inventory']>(async () => true);
  const options: MovieRetrievalEngineOptions = {
    client,
    sources,
    registrations,
    targets,
    repository,
    cache,
    control,
    inventory,
    relocate,
    physicalReservation: () => 262_144,
    startupBytes: async () => 4,
  };
  cleanup.push(async () => {
    await sources.drain();
    await control.drain();
    await cache.stop();
    if (view !== files) view.close();
    files.close();
    db.$client.close();
    rmSync(folder, { recursive: true, force: true });
  });
  const command: SchedulerControl = {
    targetId,
    token: 'grant-1',
    running: true,
    intent: 'prefetch',
    goal: 'start_buffer',
    downloadLimitBytesPerSecond: 100,
    seekOffsets: [],
    lastSheetOpenedAt: now,
  };
  return {
    db,
    logger,
    root,
    cache,
    repository,
    registrations,
    targets,
    metadata,
    relocate,
    inventory,
    post,
    events,
    command,
    makeCache,
    make: (overrides: Partial<MovieRetrievalEngineOptions> = {}) =>
      new MovieRetrievalEngine({ ...options, ...overrides }),
    hints: (values: number[]) => {
      hints = values;
    },
    vpn: (value: boolean) => {
      vpn = value;
    },
  };
}

it('refuses unknown files before opening an empty native ledger', () => {
  const h = fixture('receipt');
  writeFileSync(join(h.root, 'unknown'), '');
  expect(() => h.repository.beginRecovery()).toThrow();
  expect(h.events).toEqual([]);
});

it('does not retry creation during shutdown or after a capacity change', async () => {
  const h = fixture('receipt');
  const engine = h.make();
  await expect(engine.apply([h.command], signal())).rejects.toThrow('Physical cache');
  await expect(engine.inspect(signal(), true)).rejects.toThrow('shutdown');
  await expect(h.make({ physicalReservation: () => 262145 }).recover()).rejects.toThrow('identity');
  expect(h.events).toEqual(['registered', 'created']);
});

it.each([true, false])(
  'revalidates a bound film before native reads after restart (confirmed %s)',
  async (confirmed) => {
    const h = fixture('receipt');
    const engine = h.make();
    await expect(engine.apply([h.command], signal())).rejects.toThrow('Physical cache');
    if (!confirmed) h.relocate.mockResolvedValueOnce(false);
    if (confirmed) await engine.recover();
    else await expect(engine.recover()).rejects.toThrow();
    const previous = h.repository.list()[0]!;
    expect(previous.cacheObject).toBeTruthy();
    const observe = vi.fn(async () => undefined);
    const cache = new RetrievalCache(
      h.repository,
      {
        observe,
        async retire() {
          return undefined;
        },
      },
      h.logger,
    );
    const restarted = h.make({ cache });
    const recovered = h.repository.list()[0]!;
    expect(recovered.reconciledEpoch).toBe(h.db.select().from(retrievalCacheRuntime).get()?.epoch);
    expect(recovered.reconciledEpoch).not.toBe(previous.reconciledEpoch);
    expect(recovered.verifiedRanges).toEqual([]);
    h.relocate.mockImplementationOnce(async () => {
      const current = h.repository.list()[0]!;
      expect(current.reconciledEpoch).toBe(h.db.select().from(retrievalCacheRuntime).get()?.epoch);
      expect(current.reconciledEpoch).not.toBe(previous.reconciledEpoch);
      expect(current.verifiedRanges).toEqual([]);
      expect(h.db.select().from(retrievalCacheWriters).all()).toHaveLength(1);
      expect(observe).not.toHaveBeenCalled();
      return true;
    });
    await expect(restarted.recover()).rejects.toThrow('recovery unconfirmed');
    expect(observe).toHaveBeenCalledOnce();
    expect(h.events.filter((event) => event !== 'relocated')).toEqual([
      'registered',
      'created',
      'replayed',
    ]);
    await cache.stop();
  },
);

it.each(['directory', 'receipt'] as const)(
  'replays creation after interruption at %s and relocates once',
  async (stage) => {
    const h = fixture(stage);
    const engine = h.make();
    await expect(engine.apply([h.command], signal())).rejects.toThrow(
      'Physical cache admission unavailable',
    );
    const pending = h.repository.list()[0];
    expect(pending?.cacheObject).toBeNull();
    expect(h.events).toEqual(['registered', 'created']);
    if (stage === 'directory') await engine.recover();
    await engine.inspect(signal());
    expect(h.events).toEqual(['registered', 'created', 'replayed', 'relocated']);
    expect(h.repository.list()[0]?.id).toBe(pending?.id);
    await engine.apply([h.command], signal());
    expect(h.events).toEqual(['registered', 'created', 'replayed', 'relocated', 'rate', 'start']);
  },
);

it('joins actual registration, cache and rate-before-start, trusting only hashed payload bytes', async () => {
  const h = fixture();
  const engine = h.make();
  expect(await engine.apply([h.command], signal())).toMatchObject([
    {
      token: 'grant-1',
      observation: {
        targetId: h.command.targetId,
        running: true,
        downloadLimitBytesPerSecond: 100,
        complete: false,
        startBufferFull: false,
        failure: null,
      },
    },
  ]);
  expect(h.events).toEqual(['registered', 'relocated', 'rate', 'start']);
  const row = h.repository.list()[0];
  if (!row) throw new Error('Missing generation');
  h.hints([0, 1]);
  expect((await engine.inspect(signal())).jobs[0]).toMatchObject({
    complete: false,
    startBufferFull: false,
  });
  writeFileSync(join(h.root, row.id, 'payload'), 'abcd');
  expect((await engine.inspect(signal())).jobs[0]).toMatchObject({
    complete: false,
    startBufferFull: true,
    readySeekOffsets: [0],
  });
  writeFileSync(join(h.root, row.id, 'payload'), 'abcdxxxx');
  expect((await engine.inspect(signal())).jobs[0]).toMatchObject({ complete: false });
  writeFileSync(join(h.root, row.id, 'payload'), 'abcdefgh');
  expect((await engine.inspect(signal())).jobs[0]).toMatchObject({
    complete: true,
    favouriteThirdFull: true,
  });
  expect(h.repository.list()[0]?.lastPlayedAt).toBeNull();
  expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
  const playbackPin = h.cache.pin(row.id);
  if (playbackPin === undefined) throw new Error('Missing playback pin');
  expect(h.repository.list()[0]?.lastPlayedAt).toBe(1_000_000);
  expect(h.cache.unpin(row.id, playbackPin)).toBe(true);
  await engine.apply([{ ...h.command, token: 'stop', running: false }], signal());
  expect(h.events.at(-1)).toBe('stop');
  expect(h.metadata).toHaveBeenCalledTimes(1);
  expect(h.relocate).toHaveBeenCalledTimes(1);
});

it('connects the actual scheduler request and close to observed transfer start and stop', async () => {
  const h = fixture();
  const scheduler = new RetrievalScheduler(
    h.make(),
    () => ({ adult: true, group: 'household' }),
    h.logger,
    { ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 1000, maxConcurrent: 1 },
    () => 1_000_000,
  );
  const principal = { accountId: 'owner', profileId: 'adult' };
  expect(await scheduler.request(principal, 'sheet', h.command.targetId)).toMatchObject({
    state: 'retrieving',
  });
  expect(h.events).toEqual(['registered', 'relocated', 'rate', 'start']);
  expect(await scheduler.close(principal, 'sheet')).toBe(true);
  expect(h.events.at(-1)).toBe('stop');
  expect(await scheduler.stop()).toBe(true);
});

it('keeps uncertain client writes fenced without replaying source preparation or relocation', async () => {
  const h = fixture();
  const engine = h.make();
  h.post.mockRejectedValueOnce(new Error('Lost foreground rate receipt'));
  await expect(engine.apply([h.command], signal())).rejects.toThrow('control unconfirmed');
  await expect(engine.apply([h.command], signal())).rejects.toThrow('control unconfirmed');
  expect(h.post).toHaveBeenCalledTimes(1);
  expect(h.metadata).toHaveBeenCalledTimes(1);
  expect(h.relocate).toHaveBeenCalledTimes(1);
});

it('refuses an accepted generation owned by another private client identity', async () => {
  const h = fixture();
  const engine = h.make();
  await engine.apply([h.command], signal());
  h.db.update(retrievalRegistrations).set({ clientId: 'foreign-client' }).run();
  const writes = h.post.mock.calls.length;
  await expect(engine.inspect(signal())).rejects.toThrow('identity unavailable');
  await expect(engine.apply([{ ...h.command, token: 'another' }], signal())).rejects.toThrow(
    'identity unavailable',
  );
  expect(h.post).toHaveBeenCalledTimes(writes);
});

it('captures a finite grant before awaited native inventory and rejects post-start withdrawal', async () => {
  const h = fixture();
  let release: (value: boolean) => void = () => undefined;
  h.inventory.mockImplementationOnce(
    () =>
      new Promise<boolean>((resolve) => {
        release = resolve;
      }),
  );
  const command = { ...h.command, seekOffsets: [] as number[] };
  const pending = h.make().apply([command], signal());
  command.downloadLimitBytesPerSecond = 0;
  command.running = false;
  command.seekOffsets.push(4);
  release(true);
  expect(await pending).toMatchObject([
    { observation: { running: true, downloadLimitBytesPerSecond: 100 } },
  ]);
  const engine = h.make();
  h.inventory.mockResolvedValueOnce(true).mockResolvedValueOnce(false);
  await expect(engine.apply([{ ...h.command, token: 'withdrawn' }], signal())).rejects.toThrow(
    'inventory incomplete',
  );
});

it('refuses incomplete inventory before metadata IO or a transfer write', async () => {
  const h = fixture();
  h.inventory.mockResolvedValue(false);
  await expect(h.make().apply([h.command], signal())).rejects.toThrow('inventory incomplete');
  expect(h.metadata).not.toHaveBeenCalled();
  expect(h.post).not.toHaveBeenCalled();
});

it('retains the slot and operation pin through cancelled underlying relocation', async () => {
  const h = fixture();
  let finish: (value: boolean) => void = () => undefined;
  let entered: () => void = () => undefined;
  const pending = new Promise<boolean>((resolve) => {
    finish = resolve;
  });
  const started = new Promise<void>((resolve) => {
    entered = resolve;
  });
  const engine = h.make({
    relocate: async () => {
      entered();
      return pending;
    },
  });
  const abort = new AbortController();
  const applied = engine.apply([h.command], abort.signal);
  const refused = expect(applied).rejects.toThrow();
  await started;
  abort.abort();
  expect(h.db.select().from(retrievalCachePins).all()).toHaveLength(1);
  await expect(engine.inspect(signal())).rejects.toThrow('busy');
  finish(true);
  await refused;
  expect(h.post).not.toHaveBeenCalled();
  expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
});

it('retains the operation pin until a cancelled private control actually drains', async () => {
  const h = fixture();
  let entered: () => void = () => undefined;
  let finish: () => void = () => undefined;
  const started = new Promise<void>((resolve) => {
    entered = resolve;
  });
  const pending = new Promise<void>((resolve) => {
    finish = resolve;
  });
  h.post.mockImplementationOnce(async () => {
    entered();
    await pending;
  });
  const engine = h.make();
  const abort = new AbortController();
  const applied = engine.apply([h.command], abort.signal);
  const refused = expect(applied).rejects.toThrow();
  await started;
  abort.abort();
  await Promise.resolve();
  expect(h.db.select().from(retrievalCachePins).all()).toHaveLength(1);
  await expect(engine.inspect(signal())).rejects.toThrow('busy');
  finish();
  await refused;
  expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
});

it('does not replay an incomplete relocation or register another source on retry', async () => {
  const h = fixture();
  h.relocate.mockResolvedValue(false);
  const engine = h.make();
  await expect(engine.apply([h.command], signal())).rejects.toThrow('relocation');
  await expect(engine.apply([h.command], signal())).rejects.toThrow('control unconfirmed');
  expect(h.relocate).toHaveBeenCalledTimes(1);
  expect(h.metadata).toHaveBeenCalledTimes(1);
  expect(h.post).not.toHaveBeenCalled();
});

it('uses conservative startup progress without media-window evidence and reports VPN failure', async () => {
  const h = fixture();
  const engine = h.make({ startupBytes: async () => undefined });
  await engine.apply([h.command], signal());
  const row = h.repository.list()[0];
  if (!row) throw new Error('Missing generation');
  h.hints([0, 1]);
  writeFileSync(join(h.root, row.id, 'payload'), 'abcd');
  expect((await engine.inspect(signal())).jobs[0]).toMatchObject({ startBufferFull: false });
  h.vpn(false);
  expect((await engine.inspect(signal())).jobs[0]).toMatchObject({
    failure: 'vpn',
    complete: false,
  });
});

it('never turns unsupported seek/favourite/search into linear payload grants', async () => {
  const h = fixture();
  const engine = h.make();
  for (const control of [
    { ...h.command, seekOffsets: [4] },
    { ...h.command, intent: 'favourite' as const, goal: 'favourite_third' as const },
    { ...h.command, intent: 'search' as const, goal: 'search' as const },
  ])
    expect(await engine.apply([control], signal())).toMatchObject([
      { observation: { running: false, failure: 'source' } },
    ]);
  expect(h.metadata).not.toHaveBeenCalled();
  expect(h.repository.list()).toEqual([]);
});

it('validates the whole batch before IO and refuses unmeasured physical budgets', async () => {
  const h = fixture();
  const engine = h.make();
  expect(() => engine.apply([h.command, h.command], signal())).toThrow('Invalid engine control');
  expect(() => engine.apply([{ ...h.command, downloadLimitBytesPerSecond: 0 }], signal())).toThrow(
    'Invalid engine control',
  );
  expect(h.inventory).not.toHaveBeenCalled();
  await expect(
    h.make({ physicalReservation: () => 7 }).apply([h.command], signal()),
  ).rejects.toThrow('physical reservation');
  expect(h.repository.list()).toEqual([]);
  expect(h.relocate).not.toHaveBeenCalled();
  expect(h.post).not.toHaveBeenCalled();
});

it('retains the writer barrier between start, inspection and pause', async () => {
  const h = fixture();
  const engine = h.make();
  await engine.apply([h.command], signal());
  const retained = h.db.select().from(retrievalCacheWriters).all();
  expect(retained).toHaveLength(1);
  expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
  await engine.inspect(signal());
  await engine.apply([{ ...h.command, running: false }], signal());
  expect(h.db.select().from(retrievalCacheWriters).all()).toEqual(retained);
  expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
});

it('falls back from unavailable metadata before dispatching one stopped registration', async () => {
  const h = fixture();
  h.db
    .update(movieSourceSearches)
    .set({
      candidates: [
        {
          reference: 'f'.repeat(40),
          expectedBytes: 8,
          indexerId: 2,
          seeders: 20,
          originalLanguage: 'fr',
        },
        { reference, expectedBytes: 8, indexerId: 1, seeders: 10, originalLanguage: 'fr' },
      ],
    })
    .run();
  h.metadata.mockResolvedValueOnce(undefined);
  expect(await h.make().apply([h.command], signal())).toMatchObject([
    { observation: { running: true } },
  ]);
  expect(h.metadata.mock.calls.map(([selected]) => selected.indexerId)).toEqual([2, 1]);
  expect(h.events.filter((event) => event === 'registered')).toHaveLength(1);
});

function setCandidates(h: ReturnType<typeof fixture>, indexers: number[]) {
  h.db
    .update(movieSourceSearches)
    .set({
      candidates: indexers.map((indexerId) => ({
        reference,
        expectedBytes: 8,
        indexerId,
        seeders: 10 - indexerId,
        originalLanguage: 'fr',
      })),
    })
    .run();
}

it('bounds metadata fallback to three candidates without creating a registration', async () => {
  const h = fixture();
  setCandidates(h, [1, 2, 3, 4]);
  h.metadata.mockResolvedValue(undefined);
  await expect(h.make().apply([h.command], signal())).rejects.toThrow(
    'registration remains unconfirmed',
  );
  expect(h.metadata).toHaveBeenCalledTimes(3);
  expect(h.db.select().from(retrievalRegistrations).all()).toEqual([]);
});

it('never falls back to another source after uncertain native registration', async () => {
  const h = fixture();
  setCandidates(h, [1, 2]);
  h.vpn(false);
  await expect(h.make().apply([h.command], signal())).rejects.toThrow(
    'registration remains unconfirmed',
  );
  expect(h.metadata).toHaveBeenCalledTimes(1);
  expect(h.db.select().from(retrievalRegistrations).all()).toHaveLength(1);
});

it.each(['confirmed', 'pending'] as const)(
  'stops an active transfer on restart with a %s grant',
  async (state) => {
    const h = fixture('receipt');
    const grants = new RateGrantRepository(
      h.db,
      () => true,
      100,
      () => 1_000_000,
    );
    const engine = h.make({ grants });
    await expect(engine.apply([h.command], signal())).rejects.toThrow('Physical cache');
    await engine.apply([h.command], signal());
    h.db.update(retrievalRateGrants).set({ state }).run();
    const prior = h.db.select().from(retrievalRateGrants).get();
    expect(prior?.state).toBe(state);
    const cache = h.makeCache();
    const restarted = h.make({ grants, cache });
    h.events.length = 0;
    await restarted.recover();
    expect(h.events).toEqual(['stop', 'relocated']);
    expect(h.db.select().from(retrievalRateGrants).all()).toEqual([]);
    await cache.stop();
  },
);

it('publishes, confirms and renews finite grants only for the current authorized source', async () => {
  const h = fixture();
  let now = 1_000_000;
  let allowed = true;
  const grants = new RateGrantRepository(
    h.db,
    () => allowed,
    100,
    () => now,
  );
  const engine = h.make({ grants });
  await engine.apply([h.command], signal());
  const first = h.db.select().from(retrievalRateGrants).get();
  expect(first).toMatchObject({
    maximumRate: 100,
    wantedRate: 100,
    state: 'confirmed',
    issuedAtMs: now,
    expiresAtMs: now + 30_000,
  });
  now += 1000;
  expect(await engine.renew([h.command], signal())).toBe(true);
  const renewed = h.db.select().from(retrievalRateGrants).get();
  expect(renewed?.expiresAtMs).toBe(now + 30_000);
  expect(renewed?.token).not.toBe(first?.token);
  allowed = false;
  expect(await engine.renew([h.command], signal())).toBe(false);
  expect(h.db.select().from(retrievalRateGrants).get()?.token).toBe(renewed?.token);
  allowed = true;
  now += 30_000;
  expect(await engine.renew([h.command], signal())).toBe(false);
});

it('retains the old bound during native reduction then releases it only after exact readback', async () => {
  const h = fixture();
  const grants = new RateGrantRepository(
    h.db,
    () => true,
    100,
    () => 1_000_000,
  );
  const engine = h.make({ grants });
  await engine.apply([h.command], signal());
  const post = h.post.getMockImplementation();
  if (!post) throw new Error('Missing fixture wire');
  h.post.mockImplementation(async (command, bounded) => {
    if (command.path.endsWith('/stop'))
      expect(h.db.select().from(retrievalRateGrants).get()).toMatchObject({
        maximumRate: 100,
        wantedRate: 50,
        state: 'pending',
      });
    await post(command, bounded);
  });
  const lower = { ...h.command, token: 'lower-grant', downloadLimitBytesPerSecond: 50 };
  await engine.apply([lower], signal());
  expect(h.db.select().from(retrievalRateGrants).get()).toMatchObject({
    maximumRate: 50,
    wantedRate: 50,
    state: 'confirmed',
  });
  expect(await engine.renew([h.command], signal())).toBe(false);
  expect(await engine.renew([lower], signal())).toBe(true);
  h.post.mockImplementation(post);
  await engine.apply([{ ...lower, running: false }], signal());
  expect(h.db.select().from(retrievalRateGrants).all()).toEqual([]);
});

it('does not renew pending writes and never silently discards a running grant from the stable plan', async () => {
  const h = fixture();
  const grants = new RateGrantRepository(
    h.db,
    () => true,
    100,
    () => 1_000_000,
  );
  const engine = h.make({ grants });
  await engine.apply([h.command], signal());
  expect(await engine.renew([], signal())).toBe(false);
  h.post.mockRejectedValue(new Error('Uncertain native write'));
  await expect(
    engine.apply([{ ...h.command, downloadLimitBytesPerSecond: 50 }], signal()),
  ).rejects.toThrow('control unconfirmed');
  expect(h.db.select().from(retrievalRateGrants).get()?.state).toBe('pending');
  expect(await engine.renew([{ ...h.command, downloadLimitBytesPerSecond: 50 }], signal())).toBe(
    false,
  );
});

it('refuses rates above the independent ceiling before native transfer writes', async () => {
  const h = fixture();
  const engine = h.make({
    grants: new RateGrantRepository(
      h.db,
      () => true,
      99,
      () => 1_000_000,
    ),
  });
  await expect(engine.apply([h.command], signal())).rejects.toThrow('rate grant refused');
  expect(h.post).not.toHaveBeenCalled();
  expect(h.db.select().from(retrievalRateGrants).all()).toEqual([]);
});

it('rejects an old reservation before native inventory if the physical bound increases', async () => {
  const h = fixture();
  await h.make().apply([h.command], signal());
  h.inventory.mockClear();
  const recovered = h.make({ physicalReservation: () => 262145 });
  await expect(recovered.inspect(signal())).rejects.toThrow(
    'Accepted generation identity unavailable',
  );
  expect(h.inventory).not.toHaveBeenCalled();
  expect(h.repository.list()[0]?.reservedBytes).toBe(262144);
});

it.each(['available', 'missing'] as const)(
  'stops source selection when cancellation races with %s metadata and accepts a fresh request',
  async (result) => {
    const h = fixture();
    const engine = h.make();
    const controller = new AbortController();
    setCandidates(h, [1, 2]);
    h.metadata.mockImplementationOnce(async () => {
      controller.abort();
      return result === 'available' ? new Uint8Array(metainfo) : undefined;
    });

    await expect(engine.apply([h.command], controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(h.metadata).toHaveBeenCalledOnce();
    expect(h.db.select().from(retrievalRegistrations).all()).toEqual([]);
    expect(h.repository.list()).toEqual([]);
    expect(h.relocate).not.toHaveBeenCalled();
    expect(h.post).not.toHaveBeenCalled();

    expect(await engine.apply([h.command], signal())).toMatchObject([
      { observation: { running: true } },
    ]);
    expect(h.events.filter((event) => event === 'registered')).toHaveLength(1);
  },
);
