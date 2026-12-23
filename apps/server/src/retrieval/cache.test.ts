import { createHash, randomUUID } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Writable } from 'node:stream';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { openDatabase } from '../db/index.js';
import {
  preparationAttempts,
  preparationDemands,
  preparationTargets,
  retrievalCachePins,
} from '../db/schema.js';
import { openCacheFiles } from './cache-files.js';
import { CacheRepository } from './cache-repository.js';
import type { CacheGenerationRequest } from './cache-repository.js';
import { RetrievalCache } from './cache.js';
import type { CacheTransfer, CacheTransport } from './cache.js';
import { fingerprintPreparationLayout } from './verified-ranges.js';
import { createVerifiedGenerationSource } from '../playback/verified-generation-input.js';
import { VerifiedGenerationProber } from '../playback/verified-generation-probe.js';
import type { RetrievedMovieBinding } from '../playback/retrieved-movie-repository.js';

const layout = {
  fileSize: 8,
  pieceSize: 4,
  pieceHashes: ['abcd', 'efgh'].map((piece) => createHash('sha1').update(piece).digest('hex')),
};
const cleanup: Array<() => Promise<void>> = [];
afterEach(async () => {
  for (const close of cleanup.splice(0)) await close();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function fixture() {
  const folder = mkdtempSync(join(tmpdir(), 'popcorntv-cache-coordinator-'));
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
  let time = 3_000_000;
  let title = 0;
  const repository = new CacheRepository(db, files, () => time);
  const logger = { warn: vi.fn() };
  const observe = vi.fn<CacheTransport['observe']>(async (binding) => ({
    ...binding,
    vpnReady: true,
    layout,
    completedPieces: [0, 1],
  }));
  const retire = vi.fn<CacheTransport['retire']>(async (binding) => ({
    ...binding,
    transferRemoved: true,
    descriptorsClosed: true,
  }));
  const caches: RetrievalCache[] = [];
  const cache = (limit?: number, maxEvictions = 4) => {
    const store =
      limit === undefined ? repository : new CacheRepository(db, files, () => time, limit);
    const created = new RetrievalCache(store, { observe, retire }, logger, 100, maxEvictions);
    caches.push(created);
    return created;
  };
  cleanup.push(async () => {
    for (const instance of caches) await instance.stop();
    files.close();
    db.$client.close();
    rmSync(folder, { recursive: true, force: true });
  });
  const accepted = (): CacheGenerationRequest => {
    const demandId = randomUUID();
    const targetId = randomUUID();
    const attemptId = randomUUID();
    const at = '2026-12-07T00:00:00Z';
    title += 1;
    db.insert(preparationDemands)
      .values({ id: demandId, kind: 'movie', tmdbId: title, createdAt: at })
      .run();
    db.insert(preparationTargets)
      .values({
        id: targetId,
        demandId,
        kind: 'movie',
        tmdbId: title,
        season: -1,
        episode: -1,
        createdAt: at,
      })
      .run();
    db.insert(preparationAttempts)
      .values({
        id: attemptId,
        targetId,
        backend: 'fixture',
        state: 'accepted',
        upstreamReference: randomUUID(),
        createdAt: at,
        updatedAt: at,
      })
      .run();
    const attempt = db
      .select()
      .from(preparationAttempts)
      .all()
      .find((row) => row.id === attemptId);
    if (!attempt?.upstreamReference) throw new Error('Expected accepted fixture attempt');
    return {
      attemptId,
      backend: 'fixture',
      upstreamReference: attempt.upstreamReference,
      sourceId: 'fixture-source',
      expectedBytes: 8,
      reservedBytes: 262_144,
      priority: 1,
      layoutFingerprint: fingerprintPreparationLayout(layout),
    };
  };
  const allocate = async (instance: RetrievalCache, reservedBytes = 262_144) => {
    const request = { ...accepted(), reservedBytes };
    const result = await instance.admit(request);
    if (result.state !== 'admitted') throw new Error(`Unexpected admission ${result.state}`);
    writeFileSync(join(root, result.generation.id, 'payload'), 'abcdefgh');
    return { request, generation: result.generation };
  };
  return {
    db,
    files,
    repository,
    observe,
    retire,
    logger,
    cache,
    accepted,
    allocate,
    root,
    advance: (amount: number) => {
      time += amount;
    },
  };
}

describe('retrieval cache coordination', () => {
  async function probeFixture(gap = false) {
    const h = fixture();
    const ftyp = Buffer.from([0, 0, 0, 16, ...Buffer.from('ftypisom'), 0, 0, 0, 0]);
    const moov = Buffer.from([0, 0, 0, 9, ...Buffer.from('moov'), 0]);
    const bytes = gap
      ? Buffer.concat([ftyp, Buffer.from([0, 0, 0, 16, ...Buffer.from('freeabcdefgh')]), moov])
      : Buffer.concat([ftyp, moov, Buffer.from([0, 0, 0, 16, ...Buffer.from('mdatabcdefgh')])]);
    const pieceSize = 16;
    const probeLayout = {
      fileSize: bytes.length,
      pieceSize,
      pieceHashes: Array.from({ length: Math.ceil(bytes.length / pieceSize) }, (_, index) =>
        createHash('sha1')
          .update(bytes.subarray(index * pieceSize, (index + 1) * pieceSize))
          .digest('hex'),
      ),
    };
    const cache = h.cache();
    const request = {
      ...h.accepted(),
      expectedBytes: bytes.length,
      layoutFingerprint: fingerprintPreparationLayout(probeLayout),
    };
    const result = await cache.admit(request);
    if (result.state !== 'admitted') throw new Error('Missing probe fixture generation');
    const attempt = h.db
      .select()
      .from(preparationAttempts)
      .all()
      .find((row) => row.id === request.attemptId);
    if (!attempt) throw new Error('Missing accepted probe fixture attempt');
    const binding: RetrievedMovieBinding = {
      tmdbId: 1,
      targetId: attempt.targetId,
      generationId: result.generation.id,
      attemptId: request.attemptId,
      backend: request.backend,
      upstreamReference: request.upstreamReference,
      sourceId: request.sourceId,
      layoutFingerprint: request.layoutFingerprint,
      fileSize: bytes.length,
    };
    const probe = vi.fn(async () => ({ durationSec: 60, streams: [] }));
    const inspector = new VerifiedGenerationProber(
      { cache, repository: h.repository, files: h.files },
      probe,
    );
    const path = join(h.root, result.generation.id, 'payload');
    return { ...h, cache, binding, probeLayout, bytes, path, probe, inspector };
  }

  it('probes only a freshly hashed prefix through actual owned files and operation pins', async () => {
    const h = await probeFixture();
    writeFileSync(h.path, h.bytes.subarray(0, 32));
    expect(
      await h.inspector.inspect(h.binding, h.probeLayout, new AbortController().signal),
    ).toMatchObject({
      generationId: h.binding.generationId,
      verifiedPrefixBytes: 32,
      durationSec: 60,
    });
    expect(h.probe).toHaveBeenCalledWith(h.bytes.subarray(0, 32), expect.any(AbortSignal));
    expect(h.repository.list()[0]?.lastPlayedAt).toBeNull();
    const corrupted = Buffer.from(h.bytes);
    corrupted[0] = 255;
    writeFileSync(h.path, corrupted);
    expect(
      await h.inspector.inspect(h.binding, h.probeLayout, new AbortController().signal),
    ).toBeUndefined();
    expect(h.probe).toHaveBeenCalledTimes(1);
  });

  it('never stitches verified metadata after an unverified middle piece into the prefix', async () => {
    const h = await probeFixture(true);
    const corrupt = Buffer.from(h.bytes);
    corrupt[16] = 255;
    writeFileSync(h.path, corrupt);
    expect(
      await h.inspector.inspect(h.binding, h.probeLayout, new AbortController().signal),
    ).toBeUndefined();
    expect(h.probe).not.toHaveBeenCalled();
  });

  it('refuses a different source or piece layout before opening a probe', async () => {
    const h = await probeFixture();
    writeFileSync(h.path, h.bytes);
    await expect(
      h.inspector.inspect(
        { ...h.binding, sourceId: 'foreign' },
        h.probeLayout,
        new AbortController().signal,
      ),
    ).rejects.toThrow('generation changed');
    await expect(
      h.inspector.inspect(
        h.binding,
        { ...h.probeLayout, pieceHashes: h.probeLayout.pieceHashes.map(() => 'a'.repeat(40)) },
        new AbortController().signal,
      ),
    ).rejects.toThrow('layout mismatch');
    expect(h.probe).not.toHaveBeenCalled();
    expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
  });

  it('retains the real generation pin and slot until a cancelled probe actually drains', async () => {
    const h = await probeFixture();
    writeFileSync(h.path, h.bytes);
    let finish: (value: { durationSec: number; streams: [] }) => void = () => undefined;
    let enter: () => void = () => undefined;
    const started = new Promise<void>((resolve) => {
      enter = resolve;
    });
    h.probe.mockImplementationOnce(() => {
      enter();
      return new Promise((resolve) => {
        finish = resolve;
      });
    });
    const abort = new AbortController();
    const pending = h.inspector.inspect(h.binding, h.probeLayout, abort.signal);
    const refused = expect(pending).rejects.toThrow();
    await started;
    abort.abort();
    expect(h.db.select().from(retrievalCachePins).all()).toMatchObject([
      { generationId: h.binding.generationId },
    ]);
    await expect(
      h.inspector.inspect(h.binding, h.probeLayout, new AbortController().signal),
    ).rejects.toThrow('busy');
    finish({ durationSec: 60, streams: [] });
    await refused;
    expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
    expect(h.repository.list()[0]?.lastPlayedAt).toBeNull();
  });

  it('withdraws late probe metadata after an actual cache fence and releases its old exact pin', async () => {
    const h = await probeFixture();
    writeFileSync(h.path, h.bytes);
    h.probe.mockImplementationOnce(async () => {
      expect(await h.cache.stop()).toBe(true);
      return { durationSec: 60, streams: [] };
    });
    await expect(
      h.inspector.inspect(h.binding, h.probeLayout, new AbortController().signal),
    ).rejects.toThrow('generation changed');
    expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
  });

  it('fences further probes when operation-pin release cannot be confirmed', async () => {
    const h = await probeFixture();
    writeFileSync(h.path, h.bytes);
    h.probe.mockImplementationOnce(async () => {
      h.db.delete(retrievalCachePins).run(); // Simulate concurrent ledger loss at the storage boundary.
      return { durationSec: 60, streams: [] };
    });
    await expect(
      h.inspector.inspect(h.binding, h.probeLayout, new AbortController().signal),
    ).rejects.toThrow('pin release unconfirmed');
    await expect(
      h.inspector.inspect(h.binding, h.probeLayout, new AbortController().signal),
    ).rejects.toThrow('busy');
    expect(h.probe).toHaveBeenCalledTimes(1);
  });

  it('connects real generation descriptors and durable playback pins to verified decoder input', async () => {
    const h = fixture();
    const cache = h.cache();
    const { request, generation } = await h.allocate(cache);
    expect(await cache.refresh(generation.id)).toMatchObject({ state: 'reconciled' });
    const source = createVerifiedGenerationSource(
      { cache, repository: h.repository, files: h.files },
      {
        generationId: generation.id,
        attemptId: request.attemptId,
        layout,
        startBufferBytes: 4,
      },
    );
    const chunks: Buffer[] = [];
    await source.feed(
      new Writable({
        write(chunk: Buffer, _encoding, done) {
          chunks.push(Buffer.from(chunk));
          done();
        },
      }),
      new AbortController().signal,
    );
    expect(Buffer.concat(chunks).toString()).toBe('abcdefgh');
    expect(h.db.$client.prepare('SELECT count(*) AS n FROM retrieval_cache_pins').get()).toEqual({
      n: 1,
    });
    await source.release();
    expect(h.db.$client.prepare('SELECT count(*) AS n FROM retrieval_cache_pins').get()).toEqual({
      n: 0,
    });
    expect(cache.isCurrent()).toBe(true);
    const fresh = h.cache();
    expect(cache.isCurrent()).toBe(false);
    expect(fresh.isCurrent()).toBe(true);
    await fresh.stop();
    expect(fresh.isCurrent()).toBe(false);
  });
  it('does not report an empty cache reconciled after another coordinator fences its epoch', async () => {
    const h = fixture();
    const old = h.cache();
    const fresh = h.cache();
    expect(await old.recover()).toEqual({ state: 'stale_epoch' });
    expect(await fresh.recover()).toEqual({ state: 'reconciled', count: 0 });
    expect(h.observe).not.toHaveBeenCalled();
  });

  it('admits only accepted transfers and books retries once, without submitting a job', async () => {
    const h = fixture();
    const cache = h.cache();
    const request = h.accepted();
    expect(await cache.admit({ ...request, attemptId: 'unknown' })).toEqual({
      state: 'unconfirmed_attempt',
    });
    const first = await cache.admit(request);
    expect(first.state).toBe('admitted');
    expect(await cache.admit(request)).toEqual(first);
    expect(h.repository.list()).toHaveLength(1);
    expect(h.observe).not.toHaveBeenCalled();
    expect(h.retire).not.toHaveBeenCalled();
  });

  it('requires explicit growth instead of granting a larger retry budget silently', async () => {
    const h = fixture();
    const cache = h.cache();
    const { request, generation } = await h.allocate(cache);
    expect(await cache.admit({ ...request, reservedBytes: request.reservedBytes * 2 })).toEqual({
      state: 'reservation_growth_required',
    });
    expect((await cache.grow(generation.id, request.reservedBytes * 2, 'prefetch')).state).toBe(
      'reserve',
    );
    expect(
      (await cache.admit({ ...request, reservedBytes: request.reservedBytes * 2 })).state,
    ).toBe('admitted');
  });

  it('hashes every piece during recovery and caps each refresh', async () => {
    const h = fixture();
    const first = h.cache();
    const { generation } = await h.allocate(first);
    const reconcile = vi.spyOn(h.repository, 'reconcile');
    expect(await first.refresh(generation.id)).toMatchObject({ state: 'reconciled' });
    expect(reconcile.mock.calls.at(-1)?.[3]).toBe(128 * 1024 * 1024);
    const restarted = h.cache();
    expect(await restarted.recover()).toEqual({ state: 'reconciled', count: 1 });
    expect(reconcile.mock.calls.at(-1)?.[3]).toBeUndefined();
  });

  it('rehashes retained bytes after restart and releases only the exact old reader pin', async () => {
    const h = fixture();
    const first = h.cache();
    const { generation } = await h.allocate(first);
    const old = first.pin(generation.id);
    const restarted = h.cache();
    expect(restarted.pin(generation.id)).toBeUndefined();
    expect(await restarted.recover()).toEqual({ state: 'reconciled', count: 1 });
    const fresh = restarted.pin(generation.id);
    expect(fresh).toEqual(expect.any(String));
    expect(old).toEqual(expect.any(String));
    if (!old || !fresh) throw new Error('Expected reader pins');
    expect(first.unpin(generation.id, old)).toBe(true);
    expect(first.unpin(generation.id, old)).toBe(false);
    expect(restarted.unpin(generation.id, fresh)).toBe(true);
  });

  it('refuses another generation observation rather than returning its verified bytes', async () => {
    const h = fixture();
    const cache = h.cache();
    const first = await h.allocate(cache);
    const second = await h.allocate(cache);
    h.observe.mockResolvedValue({
      generationId: second.generation.id,
      ...second.request,
      vpnReady: true,
      layout,
      completedPieces: [0, 1],
    });
    expect(await cache.refresh(first.generation.id)).toEqual({ state: 'reconciliation_required' });
    const restarted = h.cache();
    expect(await restarted.recover()).toEqual({
      state: 'reconciliation_required',
      generationId: first.generation.id,
    });
  });

  it('stops an exact idle transfer before releasing its bytes under pressure', async () => {
    const h = fixture();
    const first = h.cache();
    const old = await h.allocate(first, 524_288);
    h.advance(300_000);
    const sample = h.files.sample(h.repository.list());
    const allocated = sample.allocated.get(old.generation.id) ?? 0;
    const committed = sample.space.cacheBytes + Math.max(0, old.request.reservedBytes - allocated);
    const cache = h.cache(committed);
    expect((await cache.recover()).state).toBe('reconciled');
    const result = await cache.admit(h.accepted());
    expect(result.state).toBe('admitted');
    expect(h.retire).toHaveBeenCalledOnce();
    expect(h.retire.mock.calls[0]?.[0]).toMatchObject({
      generationId: old.generation.id,
      upstreamReference: old.request.upstreamReference,
    });
    expect(h.repository.list().map((row) => row.id)).not.toContain(old.generation.id);
  });

  it('retains the durable eviction and budget when terminal proof cannot be obtained', async () => {
    const h = fixture();
    const first = h.cache();
    const old = await h.allocate(first, 524_288);
    h.advance(300_000);
    const sample = h.files.sample(h.repository.list());
    const committed =
      sample.space.cacheBytes +
      Math.max(0, old.request.reservedBytes - (sample.allocated.get(old.generation.id) ?? 0));
    const cache = h.cache(committed);
    await cache.recover();
    h.retire.mockResolvedValue(undefined);
    expect(await cache.admit(h.accepted())).toEqual({ state: 'eviction_unconfirmed' });
    expect(h.repository.list()).toHaveLength(1);
    const retry = h.accepted();
    expect(await cache.admit(retry)).toEqual({ state: 'eviction_in_progress' });
  });

  it.each(['reader', 'favourite'] as const)(
    'does not stop a transfer protected by a %s',
    async (protection) => {
      const h = fixture();
      const first = h.cache();
      const old = await h.allocate(first);
      if (protection === 'reader') expect(first.pin(old.generation.id)).toEqual(expect.any(String));
      else expect(first.touch(old.generation.id, 1, true)).toBe(true);
      h.advance(300_000);
      const sample = h.files.sample(h.repository.list());
      const committed =
        sample.space.cacheBytes +
        Math.max(0, old.request.reservedBytes - (sample.allocated.get(old.generation.id) ?? 0));
      const cache = h.cache(committed);
      await cache.recover();
      expect(await cache.admit(h.accepted())).toMatchObject({ state: 'pressure' });
      expect(h.retire).not.toHaveBeenCalled();
      expect(h.repository.list()).toHaveLength(1);
    },
  );

  it('bounds physical eviction work per admission and leaves remaining candidates intact', async () => {
    const h = fixture();
    const first = h.cache();
    for (let index = 0; index < 3; index += 1) await h.allocate(first);
    h.advance(300_000);
    const rows = h.repository.list();
    const sample = h.files.sample(rows);
    const committed =
      sample.space.cacheBytes +
      rows.reduce(
        (total, row) =>
          total + Math.max(0, row.reservedBytes - (sample.allocated.get(row.id) ?? 0)),
        0,
      );
    const cache = h.cache(committed, 1);
    await cache.recover();
    expect(await cache.admit({ ...h.accepted(), reservedBytes: 3 * 262_144 })).toEqual({
      state: 'eviction_budget_exhausted',
    });
    expect(h.retire).toHaveBeenCalledOnce();
    expect(h.repository.list()).toHaveLength(2);
  });

  it('keeps one occupied slot after timeout so an unresponsive adapter cannot accumulate work', async () => {
    vi.useFakeTimers();
    vi.spyOn(AbortSignal, 'timeout').mockImplementation((delay) => {
      const deadline = new AbortController();
      setTimeout(() => deadline.abort(), delay);
      return deadline.signal;
    });
    const h = fixture();
    const first = h.cache();
    const old = await h.allocate(first, 524_288);
    h.advance(300_000);
    const sample = h.files.sample(h.repository.list());
    const committed =
      sample.space.cacheBytes +
      Math.max(0, old.request.reservedBytes - (sample.allocated.get(old.generation.id) ?? 0));
    const cache = h.cache(committed);
    await cache.recover();
    let resolve: (value: undefined) => void = () => undefined;
    h.retire.mockImplementation(
      () =>
        new Promise<undefined>((done) => {
          resolve = done;
        }),
    );
    const pending = cache.admit(h.accepted());
    await vi.advanceTimersByTimeAsync(101);
    expect(await pending).toEqual({ state: 'unavailable' });
    expect(await cache.refresh(old.generation.id)).toEqual({ state: 'busy' });
    const stopping = cache.stop();
    await vi.advanceTimersByTimeAsync(101);
    expect(await stopping).toBe(false);
    resolve(undefined);
    await vi.runAllTimersAsync();
    expect(await cache.stop()).toBe(true);
  });

  it('gives each adapter call its own deadline while recovery itself has none', async () => {
    vi.useFakeTimers();
    vi.spyOn(AbortSignal, 'timeout').mockImplementation((delay) => {
      const deadline = new AbortController();
      setTimeout(() => deadline.abort(), delay);
      return deadline.signal;
    });
    const h = fixture();
    const first = h.cache();
    await h.allocate(first);
    await h.allocate(first);
    const restarted = h.cache();
    h.observe.mockImplementationOnce(
      (_binding, signal) =>
        new Promise((_done, fail) => {
          signal.addEventListener('abort', () => fail(signal.reason), { once: true });
        }),
    );
    const pending = restarted.recover();
    await vi.advanceTimersByTimeAsync(101);
    const timedOut = h.observe.mock.calls[0]?.[0].generationId;
    expect(await pending).toEqual({ state: 'reconciliation_required', generationId: timedOut });
    expect(h.observe).toHaveBeenCalledTimes(2);
    expect(await restarted.recover()).toEqual({ state: 'reconciled', count: 2 });
  });

  it('ends recovery as unavailable and keeps the slot while an adapter ignores its deadline', async () => {
    vi.useFakeTimers();
    vi.spyOn(AbortSignal, 'timeout').mockImplementation((delay) => {
      const deadline = new AbortController();
      setTimeout(() => deadline.abort(), delay);
      return deadline.signal;
    });
    const h = fixture();
    const first = h.cache();
    await h.allocate(first);
    await h.allocate(first);
    const restarted = h.cache();
    let resolve: (value: undefined) => void = () => undefined;
    h.observe.mockImplementationOnce(
      () =>
        new Promise<undefined>((done) => {
          resolve = done;
        }),
    );
    const pending = restarted.recover();
    await vi.advanceTimersByTimeAsync(201);
    expect(await pending).toEqual({ state: 'unavailable' });
    expect(h.observe).toHaveBeenCalledOnce();
    expect(await restarted.recover()).toEqual({ state: 'busy' });
    resolve(undefined);
    await vi.runAllTimersAsync();
    expect(await restarted.recover()).toEqual({ state: 'reconciled', count: 2 });
  });

  it('resumes recovery past reconciled rows, releases unprovisioned promises and reports the first failure', async () => {
    const h = fixture();
    const fence = vi.spyOn(h.repository, 'beginRecovery');
    const first = h.cache();
    const epoch = fence.mock.results[0]?.value;
    if (typeof epoch !== 'string') throw new Error('Expected a coordinator epoch');
    const a = await h.allocate(first);
    const b = await h.allocate(first);
    expect(h.repository.reserve(epoch, h.accepted()).state).toBe('reserved');
    const restarted = h.cache();
    const observeAll = h.observe.getMockImplementation();
    h.observe.mockImplementation(async (binding, signal) =>
      binding.generationId === a.generation.id ? undefined : observeAll?.(binding, signal),
    );
    expect(await restarted.recover()).toEqual({
      state: 'reconciliation_required',
      generationId: a.generation.id,
    });
    const ids = h.repository.list().map((row) => row.id);
    expect(ids).toEqual(expect.arrayContaining([a.generation.id, b.generation.id]));
    expect(ids).toHaveLength(2);
    h.observe.mockClear();
    if (observeAll) h.observe.mockImplementation(observeAll);
    expect(await restarted.recover()).toEqual({ state: 'reconciled', count: 2 });
    expect(h.observe).toHaveBeenCalledOnce();
    expect(h.observe.mock.calls[0]?.[0]).toMatchObject({ generationId: a.generation.id });
  });

  it('never sends a mutable transfer binding or starts IO after caller cancellation', async () => {
    const h = fixture();
    const cache = h.cache();
    const { generation } = await h.allocate(cache);
    h.observe.mockImplementation(async (binding: CacheTransfer) => {
      expect(Object.isFrozen(binding)).toBe(true);
      return undefined;
    });
    expect(await cache.refresh(generation.id)).toEqual({ state: 'reconciliation_required' });
    const abort = new AbortController();
    abort.abort();
    expect(await cache.refresh(generation.id, abort.signal)).toEqual({ state: 'unavailable' });
    expect(h.observe).toHaveBeenCalledOnce();
  });
});

describe('guarded client creation', () => {
  function guarded() {
    const h = fixture();
    const files = openCacheFiles(h.root, null, 65_536, undefined, { readonlyPayloads: true });
    const repository = new CacheRepository(h.db, files, () => 3_000_000);
    const createPayload = vi.fn<NonNullable<CacheTransport['createPayload']>>();
    const coordinator = () => {
      const cache = new RetrievalCache(
        repository,
        { createPayload, observe: h.observe, retire: h.retire },
        h.logger,
      );
      cleanup.unshift(async () => {
        await cache.stop();
      });
      return cache;
    };
    cleanup.unshift(async () => {
      files.close();
    });
    return { ...h, repository, createPayload, coordinator };
  }

  it('replays the original booking after a lost reply and verifies the local birth times', async () => {
    const h = guarded();
    const request = h.accepted();
    const first = h.coordinator();
    h.createPayload.mockImplementationOnce(async (row) => {
      expect(h.db.$client.inTransaction).toBe(false);
      const { device, inode, directoryInode } = h.files.create(row.id);
      h.createPayload.mockResolvedValue({ device, inode, directoryInode });
      return undefined;
    });
    expect(await first.admit(request)).toEqual({ state: 'provisioning_refused' });
    const [pending] = h.repository.list();
    expect(pending?.cacheObject).toBeNull();
    expect(pending?.reservedBytes).toBe(request.reservedBytes);
    await first.stop();
    const restarted = h.coordinator();
    expect(await restarted.recover()).toMatchObject({ state: 'reconciliation_required' });
    expect(h.createPayload).toHaveBeenCalledOnce();
    h.observe.mockImplementationOnce(async (binding) => ({
      ...binding,
      vpnReady: true,
      layout,
      completedPieces: [],
    }));
    const prepare = vi.fn(async () => undefined);
    expect(await restarted.recover(undefined, prepare)).toEqual({ state: 'reconciled', count: 1 });
    expect(prepare).toHaveBeenCalledOnce();
    const result = await restarted.admit(request);
    expect(result).toMatchObject({
      state: 'admitted',
      generation: {
        id: pending?.id,
        cacheObject: { birthtimeNs: expect.any(String), directoryBirthtimeNs: expect.any(String) },
      },
    });
    expect(h.createPayload.mock.calls.map(([row]) => [row.attemptId, row.id])).toEqual([
      [request.attemptId, pending?.id],
      [request.attemptId, pending?.id],
    ]);
    expect(h.observe).toHaveBeenCalledOnce();
  });

  it('does not bind a late receipt after cancellation', async () => {
    const h = guarded();
    const signal = new AbortController();
    const cache = h.coordinator();
    h.createPayload.mockImplementation(async (row) => {
      const identity = h.files.create(row.id);
      signal.abort();
      return identity;
    });
    expect(await cache.admit(h.accepted(), 'prefetch', signal.signal)).toEqual({
      state: 'unavailable',
    });
    await cache.stop();
    expect(h.repository.list()).toMatchObject([{ cacheObject: null }]);
  });
});
