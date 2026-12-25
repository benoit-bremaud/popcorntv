import { z } from 'zod';
import type { FastifyInstance } from 'fastify';
import type { RetrievedMovieStart } from '@popcorntv/shared';
import { apiError, callerOf, invalid } from '../http.js';
import type { ProfileRepository } from '../profiles/repository.js';
import type { RetrievedMoviePlayback } from './retrieved-movie-playback.js';

const paramsSchema = z.object({
  profileId: z.string().regex(/^[A-Za-z0-9_-]{1,128}$/),
  tmdbId: z.coerce.number().int().min(1).max(2_147_483_647),
});
const bodySchema = z.object({ audioIndex: z.int().min(0).max(99).default(0) }).strict();

/** Start outcomes with their own code; every other state is a temporary 503. */
type PlayState = Awaited<
  ReturnType<RetrievedMoviePlayback['readiness'] | RetrievedMoviePlayback['open']>
>['state'];

const PLAY_STATUS: Readonly<Partial<Record<PlayState, number>>> = {
  buffered: 200,
  ready: 201,
  waiting: 202,
  unsupported: 422,
};

/** Opens only an owned-profile admitted movie; browser fields cannot supply source/readiness evidence. */
export function registerRetrievedMovieRoutes(
  app: FastifyInstance,
  deps: {
    readonly profiles: Pick<ProfileRepository, 'exists'>;
    readonly playback: RetrievedMoviePlayback | null;
    /** Enabled, but refused at start-up (#579). */
    readonly unavailable?: boolean;
  },
): void {
  for (const method of ['GET', 'POST'] as const)
    app.route({
      method,
      url: `/profiles/:profileId/retrieval/movies/:tmdbId/${method === 'GET' ? 'readiness' : 'playback'}`,
      handler: async (request, reply) => {
        const params = paramsSchema.safeParse(request.params);
        if (!params.success) return reply.code(400).send(invalid(params.error.issues));
        const caller = callerOf(request);
        if (!deps.profiles.exists(caller.userId, params.data.profileId))
          return reply.code(404).send(apiError('profile_not_found'));
        const body = bodySchema.safeParse(request.body === undefined ? {} : request.body);
        if (!body.success) return reply.code(400).send(invalid(body.error.issues));
        if (method === 'GET' && request.body !== undefined)
          return reply.code(400).send(apiError('invalid_request'));
        if (!deps.playback)
          return reply.code(deps.unavailable ? 503 : 200).send({
            state: deps.unavailable ? 'unavailable' : 'not_configured',
            fillRatio: 0,
            retryAtMs: null,
          } satisfies RetrievedMovieStart);
        const abort = new AbortController();
        const disconnected = () => {
          abort.abort();
        };
        reply.raw.on('close', disconnected);
        if (reply.raw.destroyed) abort.abort();
        try {
          const result =
            method === 'GET'
              ? await deps.playback.readiness(
                  { accountId: caller.userId, profileId: params.data.profileId },
                  params.data.tmdbId,
                  abort.signal,
                )
              : await deps.playback.open(
                  caller,
                  params.data.profileId,
                  params.data.tmdbId,
                  body.data.audioIndex,
                  abort.signal,
                );
          if (result.state === 'not_allowed') return reply.code(403).send(apiError('forbidden'));
          if (result.state === 'busy' || result.state === 'unavailable')
            reply.header('Retry-After', '1');
          return reply.code(PLAY_STATUS[result.state] ?? 503).send(result);
        } catch {
          request.log.warn(
            { event: 'playback.retrieved.route_failed' },
            'Retrieved playback unavailable',
          );
          return reply.code(503).send(apiError('internal'));
        } finally {
          reply.raw.off('close', disconnected);
        }
      },
    });
}
