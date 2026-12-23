import { createHash, randomUUID } from 'node:crypto';
import { mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { eq } from 'drizzle-orm';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { openDatabase } from '../db/index.js';
import type { AppDatabase } from '../db/index.js';
import {
  preparationAttempts as attempts,
  preparationDemands as demands,
  preparationTargets as targets,
  retrievalCachePins as pins,
  retrievalCacheWriters as writers,
  retrievalCacheEviction as eviction,
} from '../db/schema.js';
import { openCacheFiles } from './cache-files.js';
import type { CacheFiles, CacheSample } from './cache-files.js';
import { CacheRepository } from './cache-repository.js';
import type {
  CacheGeneration,
  CacheGenerationRequest,
  CacheObservation,
  CacheEvictionProof,
} from './cache-repository.js';
import { fingerprintPreparationLayout } from './verified-ranges.js';
import { MIN_FREE_RESERVE_BYTES } from './cache-policy.js';

// Shifts a 1000-byte toy volume so the 2 GiB floor leaves the same 850-byte ceiling as 15%.
const FLOOR = MIN_FREE_RESERVE_BYTES - 150;

const layout = {
  fileSize: 8,
  pieceSize: 4,
  pieceHashes: ['abcd', 'efgh'].map((piece) => createHash('sha1').update(piece).digest('hex')),
};
const opened: AppDatabase[] = [];
const filesOpened: CacheFiles[] = [];
const folders: string[] = [];
afterEach(() => {
  filesOpened.splice(0).forEach((files) => files.close());
  opened.splice(0).forEach((db) => db.$client.close());
  folders.splice(0).forEach((folder) => rmSync(folder, { recursive: true, force: true }));
});

function evictionFixture() {
  const h = setup();
  const row = h.reserve();
  h.repo.provision(h.epoch, row.id);
  writeFileSync(h.payload(row.id), 'abcdefgh');
  h.advance(300_000);
  const sample = h.files.sample(h.repo.list());
  const physical = sample.allocated.get(row.id) ?? 0;
  const committed = sample.space.cacheBytes + Math.max(0, row.reservedBytes - physical);
  const logger = { info: vi.fn(), warn: vi.fn() };
  const repo = new CacheRepository(h.db, h.files, h.now, committed, logger);
  const demand = { entryId: 'new-demand', bytes: 1, kind: 'prefetch' as const, priority: 1 };
  const proof: CacheEvictionProof = {
    generationId: row.id,
    attemptId: row.attemptId,
    backend: row.backend,
    upstreamReference: row.upstreamReference,
    sourceId: row.sourceId,
    transferRemoved: true,
    descriptorsClosed: true,
  };
  const claim = () => {
    const result = repo.claimEviction(h.epoch, row.id, demand);
    if (!result) throw new Error('Expected eviction claim');
    return result;
  };
  return { ...h, row, logger, limited: repo, ceiling: committed, demand, proof, claim };
}

describe('effective cache eviction', () => {
  it('refuses growth that can never fit without proposing to evict another generation', () => {
    const h = evictionFixture();
    const grower = h.reserve();
    h.repo.provision(h.epoch, grower.id);
    // The delta fits under the ceiling, the whole target does not.
    const target = h.ceiling + 1;
    expect(target - grower.reservedBytes).toBeLessThanOrEqual(h.ceiling);
    expect(h.limited.grow(h.epoch, grower.id, target, 'playback')).toEqual({
      state: 'pressure',
      action: 'release_played_or_pause',
    });
    expect(h.limited.list().map((row) => row.id)).toEqual(
      expect.arrayContaining([h.row.id, grower.id]),
    );
    expect(h.limited.list().find((row) => row.id === grower.id)?.reservedBytes).toBe(
      grower.reservedBytes,
    );
  });

  it('refuses a growth claim whose whole target no longer fits the ceiling', () => {
    const h = evictionFixture();
    const growth = { ...h.demand, totalBytes: h.ceiling + 1 };
    expect(h.limited.claimEviction(h.epoch, h.row.id, growth)).toBeUndefined();
    expect(h.db.select().from(eviction).get()).toBeUndefined();
    expect(h.limited.claimEviction(h.epoch, h.row.id, h.demand)).toBeDefined();
  });

  it('claims pressure durably, blocks new users, and releases a stopped owned generation', () => {
    const h = evictionFixture();
    const claim = h.claim();
    expect(h.limited.list()).toHaveLength(1);
    expect(h.db.select().from(eviction).get()?.token).toBe(claim.token);
    expect(h.limited.pin(h.epoch, h.row.id)).toBeUndefined();
    expect(h.limited.touch(h.epoch, h.row.id, 1, true)).toBe(false);
    expect(h.limited.grow(h.epoch, h.row.id, h.row.reservedBytes + 1, 'playback').state).toBe(
      'eviction_in_progress',
    );
    expect(h.limited.provision(h.epoch, h.row.id)).toBe(false);
    expect(h.limited.reserve(h.epoch, accepted(h.db)).state).toBe('eviction_in_progress');
    expect(h.limited.claimEviction(h.epoch, h.row.id, h.demand)).toBeUndefined();

    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('evicted');

    expect(h.limited.list()).toEqual([]);
    expect(h.db.select().from(eviction).all()).toEqual([]);
    expect(h.real.sample([]).space.cacheBytes).toBeGreaterThanOrEqual(0);
    expect(h.logger.info).toHaveBeenCalledWith(
      expect.objectContaining({
        event: 'retrieval.evicted',
        generationId: h.row.id,
        reason: 'unplayed_prefetch',
      }),
      expect.any(String),
    );
    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('unconfirmed');
  });

  it('does not claim a pinned, favourite, wrong or unpressured generation', () => {
    const h = evictionFixture();
    const pin = h.limited.pin(h.epoch, h.row.id);
    expect(h.limited.claimEviction(h.epoch, h.row.id, h.demand)).toBeUndefined();
    if (!pin) throw new Error('Expected reader pin');
    h.limited.unpin(h.row.id, pin);
    h.limited.touch(h.epoch, h.row.id, 1, true);
    expect(h.limited.claimEviction(h.epoch, h.row.id, h.demand)).toBeUndefined();
    h.limited.touch(h.epoch, h.row.id, 1, false);
    expect(h.limited.claimEviction(h.epoch, 'different', h.demand)).toBeUndefined();
    expect(h.limited.claimEviction(h.epoch, h.row.id, { ...h.demand, bytes: 0 })).toBeUndefined();
    expect(h.db.select().from(eviction).all()).toEqual([]);
  });

  it('keeps bytes and promises when the transfer proof or deletion token does not match', () => {
    const h = evictionFixture();
    const claim = h.claim();
    const remove = vi.spyOn(h.files, 'removePayload');
    for (const change of [
      { generationId: 'other' },
      { attemptId: 'other' },
      { sourceId: 'other' },
      { backend: 'other' },
      { upstreamReference: 'other' },
    ])
      expect(h.limited.finishEviction(h.epoch, claim.token, { ...h.proof, ...change })).toBe(
        'unconfirmed',
      );
    expect(h.limited.finishEviction(h.epoch, 'wrong-token', h.proof)).toBe('unconfirmed');
    expect(remove).not.toHaveBeenCalled();
    expect(h.limited.list()[0]?.reservedBytes).toBe(h.row.reservedBytes);
  });

  it('rechecks durable protections immediately before physical deletion', () => {
    const h = evictionFixture();
    const claim = h.claim();
    h.db.insert(pins).values({ token: 'late-reader', generationId: h.row.id }).run();
    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('unconfirmed');
    h.limited.unpin(h.row.id, 'late-reader');
    h.db.$client
      .prepare('UPDATE retrieval_cache_generations SET favourite = 1 WHERE id = ?')
      .run(h.row.id);
    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('unconfirmed');
    expect(h.db.select().from(eviction).all()).toHaveLength(1);
  });

  it('cancels only an unmoved owned directory and requires new recovery evidence', () => {
    const h = evictionFixture();
    const claim = h.claim();
    expect(h.limited.cancelEviction(h.epoch, 'wrong')).toBe(false);
    expect(h.limited.cancelEviction(h.epoch, claim.token)).toBe(true);
    expect(h.limited.list()[0]).toMatchObject({
      reservedBytes: h.row.reservedBytes,
      reconciledEpoch: null,
      verifiedRanges: [],
    });
    expect(h.db.select().from(eviction).all()).toEqual([]);
    expect(h.limited.claimEviction(h.epoch, h.row.id, h.demand)).toBeUndefined();
  });

  it('retains the claim and budget if a crash interrupts after the directory move', () => {
    const h = evictionFixture();
    const claim = h.claim();
    const original = h.files.removePayload;
    h.files.removePayload = () => {
      renameSync(join(h.root, h.row.id), join(h.quarantine, 'pending'));
      throw new Error('simulated crash');
    };
    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('unconfirmed');
    expect(h.limited.list()[0]?.reservedBytes).toBe(h.row.reservedBytes);
    expect(h.limited.cancelEviction(h.epoch, claim.token)).toBe(false);
    const retained = h.limited.list()[0];
    if (!retained) throw new Error('Expected retained generation');
    expect(h.files.sample([{ ...retained, evicting: true }]).space.cacheBytes).toBeGreaterThan(0);
    h.files.removePayload = original;
    const reopened = new CacheRepository(connection(h.path), h.files, h.now);
    const epoch = reopened.beginRecovery();
    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('stale_epoch');

    const recovered = reopened.resumeEviction(epoch);
    if (!recovered) throw new Error('Expected durable recovery claim');
    expect(reopened.resumeEviction(h.epoch)).toBeUndefined();
    const bound = recovered.generation;
    expect(
      reopened.finishEviction(epoch, recovered.token, {
        generationId: bound.id,
        attemptId: bound.attemptId,
        backend: bound.backend,
        upstreamReference: bound.upstreamReference,
        sourceId: bound.sourceId,
        transferRemoved: true,
        descriptorsClosed: true,
      }),
    ).toBe('evicted');
    expect(reopened.list()).toEqual([]);
  });

  it('recovers after unlink succeeds but the ledger transaction cannot commit', () => {
    const h = evictionFixture();
    const claim = h.claim();
    const original = h.files.removePayload;
    h.files.removePayload = (id, identity) => {
      original.call(h.files, id, identity);
      throw new Error('simulated commit failure');
    };
    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('unconfirmed');
    expect(h.limited.list()).toHaveLength(1);
    h.files.removePayload = original;

    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('evicted');
    expect(h.limited.list()).toEqual([]);
  });

  it('preserves substituted quarantine content instead of recursively deleting it', () => {
    const h = evictionFixture();
    const claim = h.claim();
    renameSync(join(h.root, h.row.id), join(h.quarantine, 'pending'));
    const payload = join(h.quarantine, 'pending', 'payload');
    renameSync(payload, join(h.folder, 'original'));
    writeFileSync(payload, 'foreign content');

    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('unconfirmed');
    expect(h.limited.list()).toHaveLength(1);
    expect(h.logger.warn).toHaveBeenCalledWith(
      { event: 'retrieval.eviction_unconfirmed' },
      expect.any(String),
    );
    expect(() =>
      h.files.sample([
        { ...h.row, cacheObject: h.limited.list()[0]?.cacheObject ?? null, evicting: true },
      ]),
    ).toThrow('identity changed');
  });
});

function connection(path: string): AppDatabase {
  const db = openDatabase(path);
  db.$client.pragma('busy_timeout = 0');
  opened.push(db);
  return db;
}

function accepted(
  db: AppDatabase,
  overrides: Partial<CacheGenerationRequest> = {},
): CacheGenerationRequest {
  const demandId = randomUUID();
  const targetId = randomUUID();
  const attemptId = randomUUID();
  const tmdbId = db.select().from(demands).all().length + 1;
  const reference = overrides.upstreamReference ?? randomUUID();
  db.insert(demands)
    .values({ id: demandId, kind: 'movie', tmdbId, createdAt: '2026-12-04T00:00:00Z' })
    .run();
  db.insert(targets)
    .values({
      id: targetId,
      demandId,
      kind: 'movie',
      tmdbId,
      season: -1,
      episode: -1,
      createdAt: '2026-12-04T00:00:00Z',
    })
    .run();
  db.insert(attempts)
    .values({
      id: attemptId,
      targetId,
      backend: 'fixture',
      state: 'accepted',
      upstreamReference: reference,
      createdAt: '2026-12-04T00:00:00Z',
      updatedAt: '2026-12-04T00:00:00Z',
    })
    .run();
  return {
    attemptId,
    backend: 'fixture',
    upstreamReference: reference,
    sourceId: 'synthetic',
    expectedBytes: 8,
    reservedBytes: 262_144,
    priority: 1,
    layoutFingerprint: fingerprintPreparationLayout(layout),
    ...overrides,
  };
}

function setup(synthetic = false, ownerLimit = 100 * 1024 ** 3) {
  const folder = mkdtempSync(join(tmpdir(), 'popcorntv-cache-ledger-'));
  folders.push(folder);
  const root = join(folder, 'cache');
  mkdirSync(root);
  const quarantine = join(folder, 'quarantine');
  mkdirSync(quarantine, { mode: 0o700 });
  mkdirSync(join(quarantine, 'pending'), { mode: 0o700 });
  const path = join(folder, 'ledger.sqlite');
  const db = connection(path);
  const real = openCacheFiles(root, null, 65536, {
    quarantineRoot: quarantine,
    writerRoots: [root],
  });
  filesOpened.push(real);
  let time = 1_000_000;
  const now = () => time;
  // Exact-byte scenarios double filesystem allocation, while keeping SQLite and policy real.
  let physical = 0;
  const allocation = new Map<string, number>();
  const sample = vi.fn<CacheFiles['sample']>((rows) => ({
    space: {
      volumeBytes: 1000 + FLOOR,
      availableBytes: 1000 - physical + FLOOR,
      cacheBytes: physical,
    },
    allocated: new Map(rows.map((row) => [row.id, allocation.get(row.id) ?? 0])),
  }));
  const files: CacheFiles = {
    ...real,
    provisioningAllowanceBytes: synthetic ? 0 : real.provisioningAllowanceBytes,
    create: synthetic
      ? () => ({
          device: '1',
          inode: '1',
          birthtimeNs: '1',
          directoryInode: '2',
          directoryBirthtimeNs: '2',
        })
      : real.create,
    sample: synthetic ? sample : real.sample,
  };
  const repo = new CacheRepository(db, files, now, ownerLimit);
  const epoch = repo.beginRecovery();
  const reserve = (request = accepted(db)): CacheGeneration => {
    const result = repo.reserve(epoch, request, 'prefetch');
    if (result.state !== 'reserved' && result.state !== 'already_reserved')
      throw new Error(`Unexpected ${result.state}`);
    return result.generation;
  };
  const payload = (id: string) => join(root, id, 'payload');
  const observation = (row: CacheGeneration): CacheObservation => ({
    generationId: row.id,
    attemptId: row.attemptId,
    backend: row.backend,
    upstreamReference: row.upstreamReference,
    sourceId: row.sourceId,
    vpnReady: true,
    layout,
    completedPieces: [0, 1],
  });
  return {
    folder,
    quarantine,
    root,
    path,
    db,
    files,
    real,
    sample,
    repo,
    epoch,
    now,
    reserve,
    payload,
    observation,
    allocation,
    physical: (bytes: number) => {
      physical = bytes;
    },
    advance: (ms: number) => {
      time += ms;
    },
  };
}

function deferred() {
  let resolve: () => void = () => {
    throw new Error('Deferred resolver missing');
  };
  const promise = new Promise<void>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

describe('durable cache reservations', () => {
  it('reserves an accepted transfer once and retains identity across database reopen', () => {
    const h = setup();
    const request = accepted(h.db);
    const row = h.reserve(request);
    expect(
      h.repo.reserve(h.epoch, { ...request, reservedBytes: request.reservedBytes * 2 }),
    ).toEqual({ state: 'already_reserved', generation: row });
    const reopened = new CacheRepository(connection(h.path), h.files, h.now);
    expect(reopened.list()).toEqual([row]);
    expect(reopened.reserve(h.epoch, request).state).toBe('already_reserved');
  });

  it('refuses unknown, uncertain or retired attempts without sampling or booking bytes', () => {
    const h = setup(true);
    const request = accepted(h.db);
    for (const bad of [
      { ...request, attemptId: 'missing' },
      { ...request, upstreamReference: 'other' },
      { ...request, backend: 'other' },
    ])
      expect(h.repo.reserve(h.epoch, bad)).toEqual({ state: 'unconfirmed_attempt' });
    h.db
      .update(attempts)
      .set({ state: 'uncertain', upstreamReference: null })
      .where(eq(attempts.id, request.attemptId))
      .run();
    expect(h.repo.reserve(h.epoch, request).state).toBe('unconfirmed_attempt');
    h.db
      .update(attempts)
      .set({ state: 'retired', retirementReason: 'not_accepted' })
      .where(eq(attempts.id, request.attemptId))
      .run();
    expect(h.repo.reserve(h.epoch, request).state).toBe('unconfirmed_attempt');
    expect(h.repo.list()).toEqual([]);
    expect(h.sample).not.toHaveBeenCalled();
  });

  it('refuses source, layout and backend-reference collisions instead of silently adopting a generation', () => {
    const h = setup();
    const request = accepted(h.db);
    h.reserve(request);
    for (const changed of [
      { ...request, sourceId: 'different' },
      { ...request, expectedBytes: 9 },
      { ...request, layoutFingerprint: 'a'.repeat(64) },
      accepted(h.db, { upstreamReference: request.upstreamReference }),
    ])
      expect(h.repo.reserve(h.epoch, changed).state).toBe('identity_conflict');
    expect(h.repo.list()).toHaveLength(1);
  });

  it('counts shared promises across two connections and excludes overlapping SQLite writers', () => {
    const h = setup(true, 150);
    const other = new CacheRepository(connection(h.path), h.files, h.now, 150);
    const first = accepted(h.db, { reservedBytes: 100 });
    const second = accepted(h.db, { reservedBytes: 100 });
    h.sample.mockImplementationOnce((rows) => {
      expect(() => other.reserve(h.epoch, second, 'prefetch')).toThrow(/locked/);
      return {
        space: { volumeBytes: 1000 + FLOOR, availableBytes: 1000 + FLOOR, cacheBytes: 0 },
        allocated: new Map(rows.map((row) => [row.id, 0])),
      };
    });
    h.reserve(first);

    expect(other.reserve(h.epoch, second, 'prefetch')).toEqual({
      state: 'pressure',
      action: 'refuse_preparation',
    });
    expect(other.list()).toHaveLength(1);
  });

  it('does not count materialized bytes twice and includes orphan physical allocation', () => {
    const h = setup(true, 150);
    const first = h.reserve(accepted(h.db, { reservedBytes: 100 }));
    h.physical(70); // 40 materialized in this generation, 30 orphan/metadata bytes.
    h.allocation.set(first.id, 40);

    h.reserve(accepted(h.db, { reservedBytes: 20 }));

    expect(h.repo.reserve(h.epoch, accepted(h.db, { reservedBytes: 1 }), 'prefetch').state).toBe(
      'pressure',
    );
    expect(h.repo.list().map((row) => row.reservedBytes)).toEqual([100, 20]);
  });

  it('grows to an absolute target idempotently and refuses shrink or over-budget growth', () => {
    const h = setup(true, 150);
    const row = h.reserve(accepted(h.db, { reservedBytes: 100 }));

    expect(h.repo.grow(h.epoch, row.id, 140, 'playback')).toEqual({
      state: 'reserve',
      ceilingBytes: 150,
    });
    expect(h.repo.grow(h.epoch, row.id, 140, 'playback').state).toBe('reserve');
    expect(h.repo.grow(h.epoch, row.id, 151, 'playback').state).toBe('pressure');
    expect(() => h.repo.grow(h.epoch, row.id, 139, 'playback')).toThrow('cannot shrink');
    expect(h.repo.list()[0]?.reservedBytes).toBe(140);
    expect(h.repo.grow(h.epoch, 'missing', 1, 'playback').state).toBe('unconfirmed_attempt');
  });

  it('rolls back admission when the sampler fails or returns inconsistent allocation', () => {
    const h = setup(true);
    const row = h.reserve(accepted(h.db, { reservedBytes: 10 }));
    const next = accepted(h.db, { reservedBytes: 10 });
    h.sample.mockImplementationOnce(() => {
      throw new Error('volume unavailable');
    });
    expect(() => h.repo.reserve(h.epoch, next)).toThrow('volume unavailable');
    for (const sample of [
      {
        space: { volumeBytes: 1000 + FLOOR, availableBytes: 1000 + FLOOR, cacheBytes: 0 },
        allocated: new Map<string, number>(),
      },
      {
        space: { volumeBytes: 1000 + FLOOR, availableBytes: 1000 + FLOOR, cacheBytes: 0 },
        allocated: new Map([[row.id, 1]]),
      },
      {
        space: { volumeBytes: 1000 + FLOOR, availableBytes: 1000 + FLOOR, cacheBytes: 0 },
        allocated: new Map([[row.id, -1]]),
      },
    ] satisfies CacheSample[]) {
      h.sample.mockReturnValueOnce(sample);
      expect(() => h.repo.reserve(h.epoch, next)).toThrow();
    }
    expect(h.repo.list()).toHaveLength(1);
  });

  it('refuses invalid persisted-generation requests before any mutation', () => {
    const h = setup(true);
    const request = accepted(h.db);
    for (const bad of [
      { expectedBytes: 0 },
      { expectedBytes: NaN },
      { reservedBytes: -1 },
      { priority: Infinity },
      { backend: '../bad' },
      { layoutFingerprint: '?' },
      { sourceId: '\n' },
      { attemptId: '' },
    ])
      expect(() => h.repo.reserve(h.epoch, { ...request, ...bad })).toThrow(RangeError);
    expect(h.repo.list()).toEqual([]);
  });
});

describe('cache recovery fencing and coverage', () => {
  it('invalidates persisted coverage on restart, retains promises and rehashes corrupt bytes', async () => {
    const h = setup();
    const row = h.reserve();
    expect(h.repo.provision(h.epoch, row.id)).toBe(true);
    writeFileSync(h.payload(row.id), 'abcdefgh');
    await expect(h.repo.reconcile(h.epoch, h.observation(row))).resolves.toEqual([
      { start: 0, end: 8 },
    ]);
    const reopened = new CacheRepository(connection(h.path), h.files, h.now);
    const epoch = reopened.beginRecovery();
    expect(reopened.list()[0]).toMatchObject({
      reservedBytes: row.reservedBytes,
      reconciledEpoch: null,
      verifiedRanges: [],
    });
    const next = accepted(h.db);
    expect(reopened.reserve(epoch, next).state).toBe('reconciliation_required');
    await expect(
      reopened.reconcile(epoch, { ...h.observation(row), vpnReady: false }),
    ).resolves.toBeUndefined();
    expect(reopened.grow(epoch, row.id, row.reservedBytes + 1, 'playback').state).toBe(
      'reconciliation_required',
    );
    writeFileSync(h.payload(row.id), 'abcdBROKEN');

    await expect(reopened.reconcile(epoch, h.observation(row))).resolves.toEqual([
      { start: 0, end: 4 },
    ]);
    expect(reopened.reserve(epoch, next).state).toBe('reserved');
    expect(h.repo.reserve(h.epoch, next).state).toBe('stale_epoch');
  });

  it('keeps pieces verified earlier in the same epoch without hashing them again', async () => {
    const h = setup();
    const row = h.reserve();
    expect(h.repo.provision(h.epoch, row.id)).toBe(true);
    writeFileSync(h.payload(row.id), 'abcdefgh');
    await expect(h.repo.reconcile(h.epoch, h.observation(row))).resolves.toEqual([
      { start: 0, end: 8 },
    ]);
    // Delivery hashes every piece again; reconciliation only measures progress.
    writeFileSync(h.payload(row.id), 'abcdBROKEN');
    await expect(
      h.repo.reconcile(h.epoch, h.observation(h.repo.list()[0] ?? row)),
    ).resolves.toEqual([{ start: 0, end: 8 }]);
  });

  it('hashes only the given budget per call and resumes from the stored ranges', async () => {
    const h = setup();
    const row = h.reserve();
    expect(h.repo.provision(h.epoch, row.id)).toBe(true);
    writeFileSync(h.payload(row.id), 'abcdefgh');
    await expect(h.repo.reconcile(h.epoch, h.observation(row), undefined, 4)).resolves.toEqual([
      { start: 0, end: 4 },
    ]);
    await expect(
      h.repo.reconcile(h.epoch, h.observation(h.repo.list()[0] ?? row), undefined, 4),
    ).resolves.toEqual([{ start: 0, end: 8 }]);
  });

  it('hashes again ranges recorded under another epoch', async () => {
    const h = setup();
    const row = h.reserve();
    expect(h.repo.provision(h.epoch, row.id)).toBe(true);
    writeFileSync(h.payload(row.id), 'abcdefgh');
    await h.repo.reconcile(h.epoch, h.observation(row));
    h.db.$client
      .prepare("UPDATE retrieval_cache_generations SET reconciled_epoch = 'old' WHERE id = ?")
      .run(row.id);
    writeFileSync(h.payload(row.id), 'abcdBROKEN');
    await expect(
      h.repo.reconcile(h.epoch, h.observation(h.repo.list()[0] ?? row)),
    ).resolves.toEqual([{ start: 0, end: 4 }]);
  });

  it('requires all retained generations to be reconciled, not just the first one', async () => {
    const h = setup();
    const first = h.reserve();
    const second = h.reserve();
    h.repo.provision(h.epoch, first.id);
    h.repo.provision(h.epoch, second.id);
    const epoch = h.repo.beginRecovery();
    await h.repo.reconcile(epoch, h.observation(first));
    expect(h.repo.reserve(epoch, accepted(h.db)).state).toBe('reconciliation_required');
    await h.repo.reconcile(epoch, h.observation(second));
    expect(h.repo.reserve(epoch, accepted(h.db)).state).toBe('reserved');
  });

  it('refuses missing objects or mismatched transfer/source/layout evidence without reading', async () => {
    const h = setup();
    const row = h.reserve();
    await expect(h.repo.reconcile(h.epoch, h.observation(row))).resolves.toBeUndefined();
    h.repo.provision(h.epoch, row.id);
    const read = vi.spyOn(h.files, 'read');
    for (const change of [
      { generationId: 'missing' },
      { attemptId: 'different' },
      { backend: 'different' },
      { sourceId: 'different' },
      { upstreamReference: 'different' },
      { vpnReady: false },
      { layout: { ...layout, fileSize: 7 } },
      { layout: { ...layout, pieceHashes: [...layout.pieceHashes].reverse() } },
    ])
      await expect(
        h.repo.reconcile(h.epoch, { ...h.observation(row), ...change }),
      ).resolves.toBeUndefined();
    expect(read).not.toHaveBeenCalled();
  });

  it('rejects a proof that finishes after another connection starts recovery', async () => {
    const h = setup();
    const row = h.reserve();
    h.repo.provision(h.epoch, row.id);
    writeFileSync(h.payload(row.id), 'abcdefgh');
    const entered = deferred();
    const release = deferred();
    const original = h.files.read;
    h.files.read = async (id, identity, use) => {
      const result = await original(id, identity, use);
      entered.resolve();
      await release.promise;
      return result;
    };
    const pending = h.repo.reconcile(h.epoch, h.observation(row));
    await entered.promise;
    const other = new CacheRepository(connection(h.path), h.real, h.now);
    const epoch = other.beginRecovery();
    release.resolve();

    await expect(pending).resolves.toBeUndefined();
    expect(other.list()[0]).toMatchObject({ verifiedRanges: [], reconciledEpoch: null });
    expect(h.repo.provision(h.epoch, row.id)).toBe(false);
    expect(h.repo.pin(h.epoch, row.id)).toBeUndefined();
    expect(h.repo.touch(h.epoch, row.id, 1, false)).toBe(false);
    expect(h.repo.grow(h.epoch, row.id, 99_999, 'playback').state).toBe('stale_epoch');
    expect(other.touch(epoch, row.id, 1, false)).toBe(true);
  });

  it('does not let an older observation overwrite a newer revision in the same epoch', async () => {
    const h = setup();
    const row = h.reserve();
    h.repo.provision(h.epoch, row.id);
    writeFileSync(h.payload(row.id), 'abcdefgh');
    const entered = deferred();
    const release = deferred();
    const original = h.files.read;
    let first = true;
    h.files.read = async (id, identity, use) => {
      const result = await original(id, identity, use);
      if (first) {
        first = false;
        entered.resolve();
        await release.promise;
      }
      return result;
    };
    const stale = h.repo.reconcile(h.epoch, h.observation(row));
    await entered.promise;
    writeFileSync(h.payload(row.id), 'abcdFAIL');
    await expect(h.repo.reconcile(h.epoch, h.observation(row))).resolves.toEqual([
      { start: 0, end: 4 },
    ]);
    release.resolve();
    await expect(stale).resolves.toBeUndefined();
    expect(h.repo.list()[0]?.verifiedRanges).toEqual([{ start: 0, end: 4 }]);
  });

  it('cancels after file IO without publishing a partial recovery proof', async () => {
    const h = setup();
    const row = h.reserve();
    h.repo.provision(h.epoch, row.id);
    writeFileSync(h.payload(row.id), 'abcdefgh');
    const epoch = h.repo.beginRecovery();
    const controller = new AbortController();
    const original = h.files.read;
    h.files.read = async (id, identity, use) => {
      const result = await original(id, identity, use);
      controller.abort(new Error('cancelled'));
      return result;
    };

    await expect(h.repo.reconcile(epoch, h.observation(row), controller.signal)).rejects.toThrow(
      'cancelled',
    );
    expect(h.repo.list()[0]).toMatchObject({ verifiedRanges: [], reconciledEpoch: null });
    expect(h.repo.reserve(epoch, accepted(h.db)).state).toBe('reconciliation_required');
  });

  it('refuses a replaced inode or a retired attempt without publishing coverage', async () => {
    const h = setup();
    const row = h.reserve();
    h.repo.provision(h.epoch, row.id);
    renameSync(h.payload(row.id), join(h.folder, 'old'));
    writeFileSync(h.payload(row.id), 'abcdefgh');
    await expect(h.repo.reconcile(h.epoch, h.observation(row))).rejects.toThrow('identity changed');
    expect(h.repo.list()[0]?.verifiedRanges).toEqual([]);
    h.db
      .update(attempts)
      .set({ state: 'retired', retirementReason: 'finished' })
      .where(eq(attempts.id, row.attemptId))
      .run();
    await expect(h.repo.reconcile(h.epoch, h.observation(row))).resolves.toBeUndefined();
    expect(h.repo.provision(h.epoch, row.id)).toBe(false);
    expect(h.repo.grow(h.epoch, row.id, 20_000, 'playback').state).toBe('unconfirmed_attempt');
  });
});

describe('owned provisioning and reader pins', () => {
  it('refuses real filesystem provisioning near the owner ceiling before creating a directory', () => {
    const h = setup();
    const initial = h.real.sample([]).space.cacheBytes;
    const budget = h.real.provisioningAllowanceBytes;
    const limited = new CacheRepository(h.db, h.files, h.now, initial + budget);
    const result = limited.reserve(h.epoch, accepted(h.db, { reservedBytes: budget }));
    if (result.state !== 'reserved') throw new Error('Expected reservation');

    expect(limited.provision(h.epoch, result.generation.id)).toBe(false);
    // Creation remains possible afterwards: no directory was allocated by the refusal.
    expect(() => h.real.create(result.generation.id)).not.toThrow();
  });

  it('closes admission if actual provisioning exceeds its declared allowance', () => {
    const h = setup(true, 100);
    const row = h.reserve(accepted(h.db, { reservedBytes: 50 }));
    const files: CacheFiles = { ...h.files, provisioningAllowanceBytes: 10 };
    const repo = new CacheRepository(h.db, files, h.now, 100);
    h.sample.mockReturnValueOnce({
      space: { volumeBytes: 1000 + FLOOR, availableBytes: 1000 + FLOOR, cacheBytes: 0 },
      allocated: new Map([[row.id, 0]]),
    });
    h.sample.mockReturnValueOnce({
      space: { volumeBytes: 1000 + FLOOR, availableBytes: 900 + FLOOR, cacheBytes: 100 },
      allocated: new Map([[row.id, 40]]),
    });

    expect(repo.provision(h.epoch, row.id)).toBe(false);
    expect(repo.list()[0]).toMatchObject({ reconciledEpoch: null, verifiedRanges: [] });
    expect(repo.reserve(h.epoch, accepted(h.db)).state).toBe('reconciliation_required');
  });

  it('rejects a reservation smaller than the provisioning allowance without allocating', () => {
    const h = setup();
    expect(h.repo.reserve(h.epoch, accepted(h.db, { reservedBytes: 1 }))).toEqual({
      state: 'below_provisioning_allowance',
    });
    expect(h.repo.list()).toEqual([]);
  });

  it('releases only an unprovisioned, unreconciled and unprotected promise of the current epoch', () => {
    const h = setup();
    const row = h.reserve();
    const provisioned = h.reserve();
    h.repo.provision(h.epoch, provisioned.id);
    expect(h.repo.release(h.epoch, row.id)).toBe(false);
    const other = new CacheRepository(connection(h.path), h.files, h.now);
    const epoch = other.beginRecovery();
    expect(other.release(h.epoch, row.id)).toBe(false);
    expect(other.release(epoch, 'missing')).toBe(false);
    expect(other.release(epoch, provisioned.id)).toBe(false);
    expect(other.release(epoch, row.id)).toBe(true);
    expect(other.list().map((left) => left.id)).toEqual([provisioned.id]);
  });

  it('never adopts creation debris and keeps its reservation on exclusive-create failure', () => {
    const h = setup();
    const row = h.reserve();
    mkdirSync(join(h.root, row.id));
    writeFileSync(h.payload(row.id), 'not ours');
    expect(() => h.repo.provision(h.epoch, row.id)).toThrow();
    expect(h.repo.list()[0]).toMatchObject({ cacheObject: null, reservedBytes: row.reservedBytes });
    expect(h.repo.provision(h.epoch, 'missing')).toBe(false);
    expect(h.repo.pin(h.epoch, row.id)).toBeUndefined();
  });

  it('persists pins across recovery and requires an exact generation/token pair to release', async () => {
    const h = setup();
    const row = h.reserve();
    h.repo.provision(h.epoch, row.id);
    expect(h.repo.provision(h.epoch, row.id)).toBe(false);
    const old = h.repo.pin(h.epoch, row.id);
    expect(old).toBeTypeOf('string');
    const other = new CacheRepository(connection(h.path), h.files, h.now);
    const epoch = other.beginRecovery();
    expect(other.pin(epoch, row.id)).toBeUndefined();
    expect(h.db.select().from(pins).all()).toHaveLength(1);
    await other.reconcile(epoch, h.observation(row));
    const fresh = other.pin(epoch, row.id);
    if (!old || !fresh) throw new Error('Expected durable pins');
    expect(other.unpin('wrong-generation', old)).toBe(false);
    expect(h.repo.unpin(row.id, old)).toBe(true);
    expect(h.repo.unpin(row.id, old)).toBe(false);
    expect(h.db.select().from(pins).all()).toEqual([{ token: fresh, generationId: row.id }]);
    h.advance(100);
    expect(other.unpin(row.id, fresh)).toBe(true);
    expect(other.list()[0]?.lastPlayedAt).toBe(h.now());
  });

  it('maps durable reader and favourite protection into pressure decisions without deleting anything', () => {
    const h = setup(true, 20);
    const first = h.reserve(accepted(h.db, { reservedBytes: 10 }));
    const second = h.reserve(accepted(h.db, { reservedBytes: 10 }));
    h.repo.provision(h.epoch, first.id);
    h.repo.provision(h.epoch, second.id);
    h.physical(20);
    h.allocation.set(first.id, 10);
    h.allocation.set(second.id, 10);
    const token = h.repo.pin(h.epoch, first.id);
    h.repo.touch(h.epoch, second.id, 1, true);
    h.advance(300_000);
    const request = accepted(h.db, { reservedBytes: 1 });
    expect(h.repo.reserve(h.epoch, request, 'prefetch').state).toBe('pressure');
    if (!token) throw new Error('Expected pin');
    h.repo.unpin(first.id, token);
    expect(h.repo.reserve(h.epoch, request, 'prefetch')).toEqual({
      state: 'evict',
      entryId: first.id,
      reason: 'idle_playback',
    });
    expect(h.repo.list()).toHaveLength(2);
    expect(h.repo.touch(h.epoch, 'missing', 1, false)).toBe(false);
    expect(() => h.repo.touch(h.epoch, first.id, -1, false)).toThrow(RangeError);
  });
});

it.each(['hashes', 'hints'])(
  'freezes %s independently before asynchronous cache reads',
  async (mutation) => {
    const h = setup();
    const row = h.reserve();
    h.repo.provision(h.epoch, row.id);
    writeFileSync(h.payload(row.id), mutation === 'hashes' ? 'abcdFAIL' : 'abcdefgh');
    const original = h.files.read;
    const entered = deferred();
    const release = deferred();
    h.files.read = async (id, identity, use) => {
      entered.resolve();
      await release.promise;
      return original(id, identity, use);
    };
    const mutable = { ...layout, pieceHashes: [...layout.pieceHashes] };
    const completedPieces = mutation === 'hashes' ? [0, 1] : [0];
    const pending = h.repo.reconcile(h.epoch, {
      ...h.observation(row),
      layout: mutable,
      completedPieces,
    });
    await entered.promise;
    if (mutation === 'hashes')
      mutable.pieceHashes[1] = createHash('sha1').update('FAIL').digest('hex');
    else completedPieces.push(1);
    release.resolve();

    await expect(pending).resolves.toEqual([{ start: 0, end: 4 }]);
    expect(h.repo.list()[0]?.verifiedRanges).toEqual([{ start: 0, end: 4 }]);
  },
);

it('rejects excessive completion metadata before copying or opening a payload', async () => {
  const h = setup();
  const row = h.reserve();
  h.repo.provision(h.epoch, row.id);
  const read = vi.spyOn(h.files, 'read');
  await expect(
    h.repo.reconcile(h.epoch, {
      ...h.observation(row),
      completedPieces: Array<number>(65_537).fill(0),
    }),
  ).rejects.toThrow('Too many cache piece hints');
  expect(read).not.toHaveBeenCalled();
});

it('discards a proof when the accepted attempt is retired during file IO', async () => {
  const h = setup();
  const row = h.reserve();
  h.repo.provision(h.epoch, row.id);
  const epoch = h.repo.beginRecovery();
  const original = h.files.read;
  h.files.read = async (id, identity, use) => {
    const result = await original(id, identity, use);
    h.db
      .update(attempts)
      .set({ state: 'retired', retirementReason: 'finished' })
      .where(eq(attempts.id, row.attemptId))
      .run();
    return result;
  };
  await expect(h.repo.reconcile(epoch, h.observation(row))).resolves.toBeUndefined();
  expect(h.repo.list()[0]).toMatchObject({ verifiedRanges: [], reconciledEpoch: null });
});

describe('durable writer ownership', () => {
  it('survives ordinary unpin and coordinator recovery', async () => {
    const h = setup();
    const row = h.reserve();
    expect(h.repo.retainWriter(h.epoch, row.id)).toBe(false);
    h.repo.provision(h.epoch, row.id);
    expect(h.repo.retainWriter(h.epoch, row.id)).toBe(true);
    const retained = h.db.select().from(writers).all();
    expect(retained).toHaveLength(1);
    const reader = h.repo.pin(h.epoch, row.id, false);
    if (!reader) throw new Error('Expected operation pin');
    expect(h.repo.retainWriter(h.epoch, row.id)).toBe(true);
    expect(h.repo.unpin(row.id, retained[0]?.token ?? '')).toBe(false);
    expect(h.repo.unpin(row.id, reader)).toBe(true);
    expect(h.db.select().from(writers).all()).toEqual(retained);
    const other = new CacheRepository(connection(h.path), h.files, h.now);
    const epoch = other.beginRecovery();
    expect(other.retainWriter(epoch, row.id)).toBe(false);
    await other.reconcile(epoch, h.observation(row));
    expect(other.retainWriter(epoch, row.id)).toBe(true);
    expect(h.db.select().from(writers).all()).toEqual(retained);
  });

  it('allows an idle eviction claim but releases writer ownership only with exact terminal proof', () => {
    const h = evictionFixture();
    expect(h.limited.retainWriter(h.epoch, h.row.id)).toBe(true);
    const retained = h.db.select().from(writers).all();
    const claim = h.claim();
    expect(h.limited.retainWriter(h.epoch, h.row.id)).toBe(false);
    expect(
      h.limited.finishEviction(h.epoch, claim.token, {
        ...h.proof,
        descriptorsClosed: false as true,
      }),
    ).toBe('unconfirmed');
    expect(h.db.select().from(writers).all()).toEqual(retained);
    expect(h.limited.finishEviction(h.epoch, claim.token, h.proof)).toBe('evicted');
    expect(h.db.select().from(writers).all()).toEqual([]);
  });

  it('keeps reader exclusion and retains writer ownership after cancelled eviction', () => {
    const h = evictionFixture();
    h.limited.retainWriter(h.epoch, h.row.id);
    const reader = h.limited.pin(h.epoch, h.row.id, false);
    expect(h.limited.claimEviction(h.epoch, h.row.id, h.demand)).toBeUndefined();
    if (!reader) throw new Error('Expected reader');
    h.limited.unpin(h.row.id, reader);
    const claim = h.claim();
    expect(h.limited.cancelEviction(h.epoch, claim.token)).toBe(true);
    expect(h.db.select().from(writers).all()).toHaveLength(1);
  });
});

describe('writer-owned creation', () => {
  function readonlyView(h: ReturnType<typeof setup>) {
    const files = openCacheFiles(h.root, null, h.real.provisioningAllowanceBytes, undefined, {
      readonlyPayloads: true,
    });
    filesOpened.push(files);
    return files;
  }

  it('replays a lost receipt after recovery and binds only the observed empty file', () => {
    const h = setup();
    const row = h.reserve();
    const files = readonlyView(h);
    const repo = new CacheRepository(h.db, files, h.now);
    expect(repo.provision(h.epoch, row.id)).toBe(false);
    expect(h.repo.beginCreate(h.epoch, row.id)).toBe(false);
    expect(repo.beginCreate(h.epoch, row.id)).toBe(true);
    const identity = h.real.create(row.id);
    const other = new CacheRepository(connection(h.path), files, h.now);
    const epoch = other.beginRecovery();
    expect(other.release(epoch, row.id)).toBe(false);
    expect(repo.completeCreate(h.epoch, row.id, identity)).toBe(false);
    expect(other.beginCreate(epoch, row.id)).toBe(true);
    expect(other.completeCreate(epoch, row.id, { ...identity, inode: '0' })).toBe(false);
    expect(other.list()[0]?.cacheObject).toBeNull();
    const { device, directoryInode, inode } = identity;
    expect(other.completeCreate(epoch, row.id, { device, directoryInode, inode })).toBe(true);
    expect(other.list()[0]?.cacheObject).toEqual(identity);
    expect(other.pin(epoch, row.id)).toBeDefined();
    expect(other.completeCreate(epoch, row.id, identity)).toBe(false);
  });

  it('retains the exact film for shutdown below the committed ceiling and refuses another reservation', () => {
    const h = setup();
    const row = h.reserve();
    const files = readonlyView(h);
    const repo = new CacheRepository(h.db, files, h.now);
    expect(repo.completeCreate(h.epoch, row.id, h.real.create(row.id))).toBe(true);
    expect(repo.reserve(h.epoch, accepted(h.db)).state).toBe('identity_conflict');
    const limited = new CacheRepository(h.db, files, h.now, 1);
    const epoch = limited.beginRecovery();
    expect(limited.requalify(epoch, row.id)?.reconciledEpoch).toBe(epoch);
    expect(limited.retainWriter(epoch, row.id)).toBe(true);
    expect(limited.list()).toHaveLength(1);
  });

  it('refuses a replaced film file and keeps the previous epoch', () => {
    const h = setup();
    const row = h.reserve();
    const repo = new CacheRepository(h.db, readonlyView(h), h.now);
    expect(repo.completeCreate(h.epoch, row.id, h.real.create(row.id))).toBe(true);
    const payload = join(h.root, row.id, 'payload');
    renameSync(payload, join(h.folder, 'original'));
    writeFileSync(payload, '', { mode: 0o600 });
    const before = repo.list();
    expect(() => repo.requalify(h.epoch, row.id)).toThrow('identity changed');
    expect(() => repo.beginRecovery()).toThrow('identity changed');
    expect(repo.list()).toEqual(before);
    expect(repo.isCurrent(h.epoch)).toBe(true);
  });

  it('checks headroom before dispatch and preserves the binding if resampling fails', () => {
    const h = setup();
    const row = h.reserve();
    const files = readonlyView(h);
    const limited = new CacheRepository(h.db, files, h.now, row.reservedBytes);
    expect(limited.beginCreate(h.epoch, row.id)).toBe(false);
    const repo = new CacheRepository(h.db, files, h.now);
    expect(repo.beginCreate(h.epoch, row.id)).toBe(true);
    const identity = h.real.create(row.id);
    vi.spyOn(files, 'sample').mockImplementationOnce(() => {
      throw new Error('Sample unavailable');
    });
    expect(repo.completeCreate(h.epoch, row.id, identity)).toBe(false);
    expect(repo.list()[0]).toMatchObject({ cacheObject: identity, reconciledEpoch: null });
    expect(repo.pin(h.epoch, row.id)).toBeUndefined();
  });

  it('cannot start or settle local eviction through a read-only mount', () => {
    const h = evictionFixture();
    const repo = new CacheRepository(h.db, readonlyView(h), h.now, h.ceiling);
    expect(repo.claimEviction(h.epoch, h.row.id, h.demand)).toBeUndefined();
    const { token } = h.claim();
    expect(repo.resumeEviction(h.epoch)).toBeUndefined();
    expect(repo.cancelEviction(h.epoch, token)).toBe(false);
    expect(repo.finishEviction(h.epoch, token, h.proof)).toBe('unconfirmed');
    expect(h.limited.resumeEviction(h.epoch)?.token).toBe(token);
  });
});
