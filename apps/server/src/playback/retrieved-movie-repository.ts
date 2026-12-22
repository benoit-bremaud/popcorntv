import { and, eq } from 'drizzle-orm';
import type { AppDatabase } from '../db/index.js';
import {
  preparationAttempts as attempts,
  preparationTargets as targets,
  retrievalCacheGenerations as generations,
} from '../db/schema.js';

/** Durable accepted source/generation binding, never a browser-selected transfer. */
export interface RetrievedMovieBinding {
  readonly tmdbId: number;
  readonly targetId: string;
  readonly generationId: string;
  readonly attemptId: string;
  readonly backend: string;
  readonly upstreamReference: string;
  readonly sourceId: string;
  readonly layoutFingerprint: string;
  readonly fileSize: number;
}

/** Reads the one accepted attempt for a movie; uncertain/retired jobs cannot authorize playback. */
export class RetrievedMovieRepository {
  constructor(private readonly db: AppDatabase) {}

  find(tmdbId: number): RetrievedMovieBinding | undefined {
    const row = this.db
      .select({
        tmdbId: targets.tmdbId,
        targetId: targets.id,
        generationId: generations.id,
        attemptId: attempts.id,
        backend: attempts.backend,
        upstreamReference: attempts.upstreamReference,
        sourceId: generations.sourceId,
        layoutFingerprint: generations.layoutFingerprint,
        fileSize: generations.expectedBytes,
        generationBackend: generations.backend,
        generationReference: generations.upstreamReference,
      })
      .from(targets)
      .innerJoin(attempts, eq(attempts.targetId, targets.id))
      .innerJoin(generations, eq(generations.attemptId, attempts.id))
      .where(
        and(
          eq(targets.kind, 'movie'),
          eq(targets.tmdbId, tmdbId),
          eq(targets.season, -1),
          eq(targets.episode, -1),
          eq(attempts.state, 'accepted'),
        ),
      )
      .get();
    if (
      !row?.upstreamReference ||
      row.backend !== row.generationBackend ||
      row.upstreamReference !== row.generationReference
    )
      return undefined;
    return {
      tmdbId: row.tmdbId,
      targetId: row.targetId,
      generationId: row.generationId,
      attemptId: row.attemptId,
      backend: row.backend,
      upstreamReference: row.upstreamReference,
      sourceId: row.sourceId,
      layoutFingerprint: row.layoutFingerprint,
      fileSize: row.fileSize,
    };
  }
}
