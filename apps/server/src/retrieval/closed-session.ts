import { and, eq, inArray, ne } from 'drizzle-orm';
import type { FastifyBaseLogger } from 'fastify';
import type { AppDatabase } from '../db/index.js';
import {
  preparationAttempts as attempts,
  retrievalCacheEviction as eviction,
  retrievalCacheGenerations as generations,
  retrievalCachePins as pins,
  retrievalCacheWriters as writers,
  retrievalRegistrations as registrations,
} from '../db/schema.js';
import { PreparationRequestRepository } from '../discover/preparation-request-repository.js';
import type { QbittorrentClientIdentity } from './qbittorrent-control.js';

/**
 * Forgets the films of closed sessions (rule S9), before the server reads its film records.
 * `closedContainers` comes from the root-owned configuration: the close command removed these
 * containers and their film. A record of any other client stays, and so does its reservation.
 */
export function releaseClosedSessions(
  db: AppDatabase,
  client: QbittorrentClientIdentity,
  closedContainers: readonly string[],
  logger: Pick<FastifyBaseLogger, 'info' | 'warn'>,
): void {
  if (closedContainers.length === 0) return;
  const preparation = new PreparationRequestRepository(db, { logger });
  const released = db.transaction(
    () => {
      const rows = db
        .select({ id: attempts.id, state: attempts.state })
        .from(registrations)
        .innerJoin(attempts, eq(attempts.id, registrations.attemptId))
        .where(
          and(
            eq(registrations.installationId, client.installationId),
            eq(registrations.storageId, client.storageId),
            inArray(registrations.clientId, [...closedContainers]),
            ne(registrations.clientId, client.clientId),
            ne(attempts.state, 'retired'),
          ),
        )
        .all();
      for (const row of rows) {
        const film = db
          .select({ id: generations.id })
          .from(generations)
          .where(eq(generations.attemptId, row.id))
          .get();
        if (film) {
          // The server was stopped for the close, so no reader or writer is left.
          db.delete(eviction).where(eq(eviction.generationId, film.id)).run();
          db.delete(pins).where(eq(pins.generationId, film.id)).run();
          db.delete(writers).where(eq(writers.generationId, film.id)).run();
          db.delete(generations).where(eq(generations.id, film.id)).run();
        }
        const retired = preparation.retire(
          row.id,
          row.state === 'accepted'
            ? { reason: 'finished', upstreamTerminal: true, generationReleased: true }
            : { reason: 'not_accepted', dispatcherFenced: true, providerFinal: true },
        );
        if (!retired) throw new Error('Closed session release unconfirmed');
      }
      return rows.length;
    },
    { behavior: 'immediate' },
  );
  if (released > 0)
    logger.info(
      { event: 'retrieval.closed_session_released', attempts: released },
      'Films of closed retrieval sessions released',
    );
}
