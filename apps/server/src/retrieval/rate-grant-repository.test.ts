import { randomUUID } from 'node:crypto';
import { afterEach, expect, it } from 'vitest';
import { openDatabase } from '../db/index.js';
import * as schema from '../db/schema.js';
import { RateGrantRepository } from './rate-grant-repository.js';
import type { CacheGeneration } from './cache-repository.js';
import type { QbittorrentObservation } from './qbittorrent-control.js';
import type { SchedulerControl } from './scheduler.js';

const opened: ReturnType<typeof openDatabase>[] = [];
afterEach(() => {
  for (const db of opened.splice(0)) db.$client.close();
});

function fixture() {
  const db = openDatabase(':memory:');
  opened.push(db);
  const epoch = randomUUID();
  db.insert(schema.retrievalCacheRuntime).values({ id: 1, epoch }).run();
  let time = 1_000_000;
  const grants = new RateGrantRepository(
    db,
    () => true,
    100,
    () => time,
  );
  const seed = (tmdbId: number) => {
    const demandId = randomUUID(),
      targetId = randomUUID(),
      attemptId = randomUUID(),
      id = randomUUID();
    const reference = String(tmdbId).repeat(40);
    db.insert(schema.preparationDemands)
      .values({ id: demandId, kind: 'movie', tmdbId, createdAt: '2026-12-13' })
      .run();
    db.insert(schema.preparationTargets)
      .values({
        id: targetId,
        demandId,
        kind: 'movie',
        tmdbId,
        season: -1,
        episode: -1,
        createdAt: '2026-12-13',
      })
      .run();
    db.insert(schema.preparationAttempts)
      .values({
        id: attemptId,
        targetId,
        backend: 'qbittorrent',
        state: 'accepted',
        upstreamReference: reference,
        createdAt: '2026-12-13',
        updatedAt: '2026-12-13',
      })
      .run();
    db.insert(schema.retrievalCacheGenerations)
      .values({
        id,
        attemptId,
        backend: 'qbittorrent',
        upstreamReference: reference,
        sourceId: 'private-source-' + tmdbId,
        layoutFingerprint: 'a'.repeat(64),
        expectedBytes: 8,
        reservedBytes: 262_144,
        cacheObject: {
          device: '1',
          inode: String(tmdbId + 1),
          birthtimeNs: '1',
          directoryInode: String(tmdbId + 100),
          directoryBirthtimeNs: '1',
        },
        reconciledEpoch: epoch,
        priority: 1,
        lastOpenedAt: time,
      })
      .run();
    const row = db
      .select()
      .from(schema.retrievalCacheGenerations)
      .all()
      .find((item) => item.id === id);
    if (!row) throw new Error('Missing fixture generation');
    const control: SchedulerControl = {
      targetId,
      token: 'test-grant',
      running: true,
      downloadLimitBytesPerSecond: 60,
      intent: 'prefetch',
      goal: 'start_buffer',
      seekOffsets: [],
      lastSheetOpenedAt: time,
    };
    return { row, control };
  };
  const observation = (
    row: CacheGeneration,
    rate: number,
    phase: 'running' | 'paused',
  ): QbittorrentObservation => ({
    binding: {
      generationId: row.id,
      attemptId: row.attemptId,
      backend: row.backend,
      upstreamReference: row.upstreamReference,
      sourceId: row.sourceId,
      expectedBytes: row.expectedBytes,
      layoutFingerprint: row.layoutFingerprint,
    },
    phase,
    observedAtMs: time,
    downloadLimitBytesPerSecond: rate,
    vpnReady: true,
    ratePolicyEnforced: true,
    sequential: true,
    layout: { fileSize: 8, pieceSize: 4, pieceHashes: ['b'.repeat(40), 'c'.repeat(40)] },
    completedPieces: [],
  });
  return {
    db,
    epoch,
    grants,
    seed,
    observation,
    advance: (delta: number) => {
      time += delta;
    },
  };
}

it('enforces an aggregate ceiling across confirmed and expired retained bounds', () => {
  const h = fixture();
  const a = h.seed(1),
    b = h.seed(2);
  expect(h.grants.publish(a.row, a.control, h.observation(a.row, 1, 'paused'))).toBe(true);
  expect(h.grants.settle(a.row, a.control, h.observation(a.row, 60, 'running'))).toBe(true);
  expect(h.grants.publish(b.row, b.control, h.observation(b.row, 1, 'paused'))).toBe(false);
  h.advance(30_000);
  expect(
    h.grants.publish(
      b.row,
      { ...b.control, downloadLimitBytesPerSecond: 40 },
      h.observation(b.row, 1, 'paused'),
    ),
  ).toBe(false);
  expect(
    h.grants.reconcilePaused(a.row, a.control.targetId, h.observation(a.row, 60, 'paused')),
  ).toBe(true);
  expect(h.grants.publish(b.row, b.control, h.observation(b.row, 1, 'paused'))).toBe(true);
});

it('requires confirmed reduction before reallocating its old cap', () => {
  const h = fixture();
  const a = h.seed(1),
    b = h.seed(2);
  h.grants.publish(a.row, a.control, h.observation(a.row, 1, 'paused'));
  h.grants.settle(a.row, a.control, h.observation(a.row, 60, 'running'));
  const lower = { ...a.control, downloadLimitBytesPerSecond: 40 };
  expect(h.grants.publish(a.row, lower, h.observation(a.row, 60, 'running'))).toBe(true);
  expect(h.grants.publish(b.row, b.control, h.observation(b.row, 1, 'paused'))).toBe(false);
  expect(
    h.grants.reconcilePaused(a.row, a.control.targetId, h.observation(a.row, 60, 'paused')),
  ).toBe(false);
  expect(h.grants.settle(a.row, lower, h.observation(a.row, 40, 'running'))).toBe(true);
  expect(h.grants.publish(b.row, b.control, h.observation(b.row, 1, 'paused'))).toBe(true);
});

it('renews the complete stable set atomically and refuses foreign identities or dropped jobs', () => {
  const h = fixture();
  const a = h.seed(1),
    b = h.seed(2);
  const low = { ...b.control, downloadLimitBytesPerSecond: 40 };
  h.grants.publish(a.row, a.control, h.observation(a.row, 1, 'paused'));
  h.grants.settle(a.row, a.control, h.observation(a.row, 60, 'running'));
  h.grants.publish(b.row, low, h.observation(b.row, 1, 'paused'));
  h.grants.settle(b.row, low, h.observation(b.row, 40, 'running'));
  const before = h.db.select().from(schema.retrievalRateGrants).all();
  h.advance(1000);
  expect(
    h.grants.renew([
      { row: a.row, control: a.control },
      { row: b.row, control: { ...low, targetId: a.control.targetId } },
    ]),
  ).toBe(false);
  expect(h.db.select().from(schema.retrievalRateGrants).all()).toEqual(before);
  expect(h.grants.renew([{ row: a.row, control: a.control }])).toBe(false);
  expect(
    h.grants.renew([
      { row: a.row, control: a.control },
      { row: b.row, control: low },
    ]),
  ).toBe(true);
  expect(
    h.db
      .select()
      .from(schema.retrievalRateGrants)
      .all()
      .every((grant) => grant.expiresAtMs === 1_031_000),
  ).toBe(true);
  expect(
    h.grants.publish(
      { ...a.row, reconciledEpoch: randomUUID() },
      a.control,
      h.observation(a.row, 60, 'running'),
    ),
  ).toBe(false);
});

it('settles an interrupted grant only after a fresh paused readback with its old token', () => {
  const h = fixture();
  const { row, control } = h.seed(1);
  const target = control.targetId;
  const paused = h.observation(row, 1, 'paused');
  expect(h.grants.publish(row, control, paused)).toBe(true);
  const grant = h.db.select().from(schema.retrievalRateGrants).get()!;
  expect(h.grants.reconcilePaused(row, target, paused, grant.token)).toBe(false);
  h.db.update(schema.retrievalRateGrants).set({ epoch: randomUUID() }).run();
  expect(h.grants.reconcilePaused(row, target, paused, randomUUID())).toBe(false);
  expect(
    h.grants.reconcilePaused(row, target, h.observation(row, 60, 'running'), grant.token),
  ).toBe(false);
  h.advance(5001);
  expect(h.grants.reconcilePaused(row, target, paused, grant.token)).toBe(false);
  expect(h.grants.reconcilePaused(row, target, h.observation(row, 1, 'paused'), grant.token)).toBe(
    true,
  );
});
