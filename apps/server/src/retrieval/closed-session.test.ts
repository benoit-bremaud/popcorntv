import { randomUUID } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { eq } from 'drizzle-orm';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { openDatabase, type AppDatabase } from '../db/index.js';
import {
  preparationAttempts as attempts,
  preparationDemands as demands,
  preparationTargets as targets,
  retrievalCacheEviction as eviction,
  retrievalCacheGenerations as generations,
  retrievalCachePins as pins,
  retrievalCacheWriters as writers,
  retrievalRateGrants as grants,
  retrievalRegistrations as registrations,
} from '../db/schema.js';
import { openCacheFiles, type CacheFiles } from './cache-files.js';
import { CacheRepository } from './cache-repository.js';
import { releaseClosedSessions } from './closed-session.js';

const OLD = '1'.repeat(64);
const client = {
  installationId: 'c'.repeat(16),
  clientId: '2'.repeat(64),
  storageId: '6f1c2a4e-1b2d-4c3e-8f4a-5b6c7d8e9f01',
  namespaceId: 'net:[4026531840]',
};

describe('films of closed sessions (S9)', () => {
  let db: AppDatabase;
  let folder: string;
  let files: CacheFiles;
  const logger = { info: vi.fn(), warn: vi.fn() };

  beforeEach(() => {
    db = openDatabase(':memory:');
    folder = mkdtempSync(join(tmpdir(), 'pctv-closed-'));
    files = openCacheFiles(folder, null, 65_536, undefined, { readonlyPayloads: true });
    logger.info.mockClear();
  });
  afterEach(() => {
    files.close();
    db.$client.close();
    rmSync(folder, { recursive: true, force: true });
  });

  /** One download as the server left it. Its film file is already deleted. */
  function record(
    patch: Partial<typeof registrations.$inferInsert> = {},
    state: 'accepted' | 'uncertain' = 'accepted',
  ) {
    const attemptId = randomUUID();
    const targetId = randomUUID();
    const demandId = randomUUID();
    const at = new Date().toISOString();
    const tmdbId = db.select().from(demands).all().length + 1;
    db.insert(demands).values({ id: demandId, kind: 'movie', tmdbId, createdAt: at }).run();
    db.insert(targets)
      .values({
        id: targetId,
        demandId,
        kind: 'movie',
        tmdbId,
        season: -1,
        episode: -1,
        createdAt: at,
        resolution: 'needs_preparation',
        observedAtMs: 1,
        validUntilMs: 2,
      })
      .run();
    const reference = attemptId.replaceAll('-', '').padEnd(40, '0');
    db.insert(attempts)
      .values({
        id: attemptId,
        targetId,
        backend: 'qbittorrent',
        state,
        upstreamReference: state === 'accepted' ? reference : null,
        createdAt: at,
        updatedAt: at,
      })
      .run();
    db.insert(registrations)
      .values({
        attemptId,
        reference,
        sourceId: 'source',
        sourceName: 'film.mp4',
        expectedBytes: 8,
        layoutFingerprint: 'e'.repeat(64),
        ...client,
        clientId: OLD,
        dispatchedAtMs: 1,
        ...patch,
      })
      .run();
    return { attemptId, targetId, reference };
  }

  function film(attempt: ReturnType<typeof record>): string {
    const id = randomUUID();
    db.insert(generations)
      .values({
        id,
        attemptId: attempt.attemptId,
        backend: 'qbittorrent',
        upstreamReference: attempt.reference,
        sourceId: 'source',
        layoutFingerprint: 'e'.repeat(64),
        expectedBytes: 8,
        reservedBytes: 65_544,
        cacheObject: {
          device: '1',
          directoryInode: '2',
          inode: '3',
          birthtimeNs: '4',
          directoryBirthtimeNs: '5',
        },
        lastOpenedAt: 0,
        priority: 1,
      })
      .run();
    return id;
  }

  const state = (id: string) => db.select().from(attempts).where(eq(attempts.id, id)).get();
  const start = () => new CacheRepository(db, files).beginRecovery();
  const release = (closed: readonly string[] = [OLD]) =>
    releaseClosedSessions(db, client, closed, logger);

  it('lets the server start again once the closed session is named', () => {
    const attempt = record();
    const id = film(attempt);
    db.insert(pins).values({ token: 'reader', generationId: id }).run();
    db.insert(writers).values({ token: 'writer', generationId: id }).run();
    db.insert(eviction)
      .values({ id: 1, token: 'claim', generationId: id, reason: 'idle_playback' })
      .run();
    db.insert(grants)
      .values({
        generationId: id,
        targetId: attempt.targetId,
        epoch: 'old',
        token: 'grant',
        issuedAtMs: 0,
        expiresAtMs: 1,
        maximumRate: 1,
        wantedRate: 1,
        state: 'pending',
      })
      .run();
    expect(start).toThrow();

    release();

    for (const table of [generations, pins, writers, eviction, grants])
      expect(db.select().from(table).all()).toEqual([]);
    expect(start()).toEqual(expect.any(String));
    expect(state(attempt.attemptId)).toMatchObject({
      state: 'retired',
      retirementReason: 'finished',
    });
    // The film may be asked for again: its local availability is read afresh.
    expect(db.select().from(targets).get()).toMatchObject({ resolution: 'unresolved' });
    expect(logger.info).toHaveBeenCalledWith(
      { event: 'retrieval.closed_session_released', attempts: 1 },
      expect.any(String),
    );
  });

  it('retires a download that was never confirmed, and one without a film', () => {
    const uncertain = record({}, 'uncertain');
    const accepted = record();
    release();
    expect(state(uncertain.attemptId)?.retirementReason).toBe('not_accepted');
    expect(state(accepted.attemptId)?.retirementReason).toBe('finished');
  });

  it('releases a film of an earlier installation, which kept the same database', () => {
    film(record({ installationId: 'd'.repeat(16), storageId: randomUUID() }));
    release();
    expect(start()).toEqual(expect.any(String));
  });

  it('keeps the film of a session that is not named, until it is', () => {
    const other = '3'.repeat(64);
    const closed = record();
    film(closed);
    const open = record({ clientId: other });
    const kept = film(open);
    const before = db.select().from(generations).where(eq(generations.id, kept)).get();
    for (let read = 0; read < 2; read += 1) {
      release();
      expect(db.select().from(generations).all()).toEqual([before]);
      expect(state(open.attemptId)?.state).toBe('accepted');
    }
    expect(state(closed.attemptId)?.state).toBe('retired');
    const releases = logger.info.mock.calls.filter(
      ([fields]) => (fields as { event: string }).event === 'retrieval.closed_session_released',
    );
    expect(releases).toHaveLength(1);
    release([OLD, other]);
    expect(db.select().from(generations).all()).toEqual([]);
    expect(state(open.attemptId)?.state).toBe('retired');
  });

  it('does nothing the second time', () => {
    film(record());
    release();
    const before = db.select().from(attempts).all();
    logger.info.mockClear();
    release();
    expect(db.select().from(attempts).all()).toEqual(before);
    expect(logger.info).not.toHaveBeenCalled();
  });

  it.each([
    ['nothing is named', {}, []],
    ['only another container is named', {}, ['3'.repeat(64)]],
    ['the film belongs to the running client', { clientId: client.clientId }, [client.clientId]],
  ])('keeps the film and its reservation when %s', (_case, patch, closed) => {
    const attempt = record(patch);
    film(attempt);
    release(closed);
    expect(db.select().from(generations).all()).toHaveLength(1);
    expect(state(attempt.attemptId)?.state).toBe('accepted');
    expect(start).toThrow();
  });

  it('releases all or nothing', () => {
    const first = film(record());
    const second = record();
    film(second);
    db.$client.exec(
      `CREATE TRIGGER refuse BEFORE UPDATE ON preparation_attempts
       WHEN NEW.id = '${second.attemptId}' BEGIN SELECT RAISE(IGNORE); END`,
    );
    expect(() => release()).toThrow('Closed session release unconfirmed');
    expect(
      db
        .select()
        .from(generations)
        .all()
        .map((row) => row.id),
    ).toContain(first);
    expect(db.select().from(generations).all()).toHaveLength(2);
  });
});
