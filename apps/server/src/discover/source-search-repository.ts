import { randomUUID } from 'node:crypto';
import { and, eq, gt, lte, sql } from 'drizzle-orm';
import type { SourceSearchStatus } from '@popcorntv/shared';
import type { AppDatabase } from '../db/index.js';
import { movieSourceSearches as searches, sourceIndexerBackoff as backoff } from '../db/schema.js';
import type { SourceCandidate } from './source-search.js';

/** SQLite fences shared title searches and retains independent indexer cooldowns across restart. */
export class SourceSearchRepository {
  constructor(
    private readonly db: AppDatabase,
    private readonly now: () => number = Date.now,
  ) {}

  /** Fresh public outcome only; expired or missing results need another explicit sheet opening. */
  observe(tmdbId: number): SourceSearchStatus {
    const row = this.db.select().from(searches).where(eq(searches.tmdbId, tmdbId)).get();
    if (!row || row.retryAtMs <= this.now())
      return { state: 'idle', candidateCount: 0, retryAtMs: null };
    return { state: row.state, candidateCount: row.candidates.length, retryAtMs: row.retryAtMs };
  }

  /** Acquires a two-minute lease, or returns the current outcome; stale tokens cannot finish. */
  claim(tmdbId: number): string | SourceSearchStatus {
    if (!Number.isSafeInteger(tmdbId) || tmdbId < 1 || tmdbId > 2_147_483_647)
      throw new Error('invalid source search identity');
    return this.db.transaction(
      () => {
        const now = this.now();
        this.db
          .delete(searches)
          .where(lte(searches.updatedAtMs, now - 86_400_000))
          .run();
        this.db.delete(backoff).where(lte(backoff.untilMs, now)).run();
        const current = this.observe(tmdbId);
        if (current.state !== 'idle') return current;
        const token = randomUUID();
        this.db
          .insert(searches)
          .values({
            tmdbId,
            token,
            state: 'searching',
            candidates: [],
            updatedAtMs: now,
            retryAtMs: now + 120_000,
          })
          .onConflictDoUpdate({
            target: searches.tmdbId,
            set: {
              token,
              state: 'searching',
              candidates: [],
              updatedAtMs: now,
              retryAtMs: now + 120_000,
            },
          })
          .run();
        return token;
      },
      { behavior: 'immediate' },
    );
  }

  /** Publishes provisional evidence only for the current lease; never mutates acquisition state. */
  finish(
    tmdbId: number,
    token: string,
    state: 'sources_found' | 'inconclusive' | 'unsupported' | 'stopped',
    candidates: readonly SourceCandidate[],
  ): SourceSearchStatus {
    const now = this.now();
    const retryDelayMs = state === 'inconclusive' ? 60_000 : 300_000;
    const changed = this.db
      .update(searches)
      .set({
        state,
        candidates: [...candidates],
        updatedAtMs: now,
        retryAtMs: now + (state === 'stopped' ? 0 : retryDelayMs),
      })
      .where(
        and(
          eq(searches.tmdbId, tmdbId),
          eq(searches.token, token),
          eq(searches.state, 'searching'),
          gt(searches.retryAtMs, now),
        ),
      )
      .run().changes;
    if (changed && state === 'stopped') return { state, candidateCount: 0, retryAtMs: null };
    return this.observe(tmdbId);
  }

  /** #437 consumes fresh server-side evidence; clients never receive these references. */
  candidates(tmdbId: number): readonly SourceCandidate[] {
    if (this.observe(tmdbId).state !== 'sources_found') return [];
    return (
      this.db.select().from(searches).where(eq(searches.tmdbId, tmdbId)).get()?.candidates ?? []
    );
  }

  /** Indexer zero represents failure to read the local Prowlarr inventory itself. */
  deferred(indexerId: number): boolean {
    const row = this.db.select().from(backoff).where(eq(backoff.indexerId, indexerId)).get();
    return row !== undefined && row.untilMs > this.now();
  }

  /** Preserve the longest provider delay; neither negative nor unbounded retry times are stored. */
  defer(indexerId: number, delayMs: number): void {
    if (!Number.isSafeInteger(indexerId) || indexerId < 0 || !Number.isFinite(delayMs))
      throw new Error('invalid source indexer backoff');
    const untilMs = this.now() + Math.min(30 * 86_400_000, Math.max(60_000, delayMs));
    this.db
      .insert(backoff)
      .values({ indexerId, untilMs })
      .onConflictDoUpdate({
        target: backoff.indexerId,
        set: { untilMs: sql`max(${backoff.untilMs}, ${untilMs})` },
      })
      .run();
  }
}
