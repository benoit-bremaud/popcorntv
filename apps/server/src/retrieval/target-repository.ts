import { randomUUID } from 'node:crypto';
import { and, eq } from 'drizzle-orm';
import type { AppDatabase } from '../db/index.js';
import { preparationDemands as demands, preparationTargets as targets } from '../db/schema.js';
import { PreparationRequestRepository } from '../discover/preparation-request-repository.js';

/** Reuses a title's durable target without creating a wishlist entry or retrieval attempt. */
export class MovieRetrievalTargetRepository {
  private readonly preparation: PreparationRequestRepository;

  constructor(private readonly db: AppDatabase) {
    this.preparation = new PreparationRequestRepository(db);
  }

  /** Resolve the original movie identity without adopting a caller-selected discovery ID. */
  movieId(targetId: string): number | undefined {
    return this.db
      .select({ tmdbId: targets.tmdbId })
      .from(targets)
      .where(
        and(
          eq(targets.id, targetId),
          eq(targets.kind, 'movie'),
          eq(targets.season, -1),
          eq(targets.episode, -1),
        ),
      )
      .get()?.tmdbId;
  }

  /** Safe lookup used before admission; a rejected request must never create database rows. */
  findMovie(tmdbId: number): string | undefined {
    return this.db
      .select({ id: targets.id })
      .from(targets)
      .where(
        and(
          eq(targets.kind, 'movie'),
          eq(targets.tmdbId, tmdbId),
          eq(targets.season, -1),
          eq(targets.episode, -1),
        ),
      )
      .get()?.id;
  }

  ensureMovie(tmdbId: number): string {
    if (!Number.isSafeInteger(tmdbId) || tmdbId < 1 || tmdbId > 2_147_483_647)
      throw new RangeError('Invalid movie identity');
    return this.db.transaction(
      () => {
        this.db
          .insert(demands)
          .values({ id: randomUUID(), kind: 'movie', tmdbId, createdAt: new Date().toISOString() })
          .onConflictDoNothing({ target: [demands.kind, demands.tmdbId] })
          .run();
        const demand = this.db
          .select({ id: demands.id })
          .from(demands)
          .where(and(eq(demands.kind, 'movie'), eq(demands.tmdbId, tmdbId)))
          .get();
        if (!demand) throw new Error('Movie demand missing after insertion');
        return this.preparation.ensureTarget(demand.id);
      },
      { behavior: 'immediate' },
    );
  }
}
