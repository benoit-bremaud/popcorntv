import { z } from 'zod';
import type { FastifyInstance } from 'fastify';
import type { SourceSearchStatus } from '@popcorntv/shared';
import { apiError, callerOf, invalid } from '../http.js';
import type { ProfileRepository } from '../profiles/repository.js';
import type { MovieSourceSearch } from './source-search.js';

const paramsSchema = z.object({
  profileId: z.string().min(1).max(128),
  tmdbId: z.coerce.number().int().min(1).max(2_147_483_647),
});

/** Authorize explicit sheet searches separately from safe observations and wishlist writes. */
export function registerSourceSearchRoutes(
  app: FastifyInstance,
  deps: {
    readonly profiles: Pick<ProfileRepository, 'exists'>;
    readonly search: MovieSourceSearch | null;
    /** Retrieval is enabled, but refused at start-up (#579). */
    readonly unavailable?: boolean;
  },
): void {
  for (const method of ['GET', 'POST'] as const) {
    app.route({
      method,
      url: '/profiles/:profileId/retrieval/movies/:tmdbId/search',
      handler: async (request, reply) => {
        const params = paramsSchema.safeParse(request.params);
        if (!params.success) return reply.code(400).send(invalid(params.error.issues));
        if (!deps.profiles.exists(callerOf(request).userId, params.data.profileId))
          return reply.code(404).send(apiError('profile_not_found'));
        if (request.body !== undefined) return reply.code(400).send(apiError('invalid_request'));
        if (deps.unavailable) return reply.code(503).send(apiError('internal'));
        if (!deps.search)
          return reply.send({
            state: 'not_configured',
            candidateCount: 0,
            retryAtMs: null,
          } satisfies SourceSearchStatus);
        try {
          const status =
            method === 'POST'
              ? await deps.search.search(params.data.tmdbId)
              : deps.search.observe(params.data.tmdbId);
          if (method === 'POST')
            request.log.info(
              {
                event: 'discovery.sheet.checked',
                state: status.state,
                candidateCount: status.candidateCount,
              },
              'Sheet source search completed',
            );
          return reply.type('application/json').send(status);
        } catch {
          // Never send/log SQLite parameters, source URLs or credentials from a failed search.
          request.log.warn(
            { event: 'discovery.sheet.failed', reason: 'search_unavailable' },
            'Sheet source search unavailable',
          );
          return reply.code(503).send(apiError('internal'));
        }
      },
    });
  }
}
