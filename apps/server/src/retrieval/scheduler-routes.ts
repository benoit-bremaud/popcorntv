import { z } from 'zod';
import type { FastifyInstance, FastifyReply } from 'fastify';
import type { RetrievalQueueStatus } from '@popcorntv/shared';
import { apiError, callerOf, invalid } from '../http.js';
import type { ProfileRepository } from '../profiles/repository.js';
import type { RetrievalScheduler } from './scheduler.js';
import type { MovieRetrievalTargetRepository } from './target-repository.js';

const identity = z.string().regex(/^[A-Za-z0-9_-]{1,128}$/);
const movieParams = z.object({
  profileId: identity,
  tmdbId: z.coerce.number().int().min(1).max(2_147_483_647),
});
const consumerParams = z.object({ profileId: identity, consumerId: identity });
const requestBody = z.object({ consumerId: identity }).strict();

function sendStatus(reply: FastifyReply, status: RetrievalQueueStatus, accepted = false) {
  if (status.state === 'not_allowed') return reply.code(403).send(apiError('forbidden'));
  if (status.state === 'busy') reply.header('retry-after', '1');
  return reply.code(statusCode(status.state, accepted)).send(status);
}

function statusCode(state: RetrievalQueueStatus['state'], accepted: boolean): number {
  if (state === 'busy') return 429;
  if (state === 'unavailable') return 503;
  return accepted ? 202 : 200;
}

/** Signed-in, profile-owned demands; browsers cannot choose transfer IDs, sources or playback priority. */
export function registerRetrievalSchedulerRoutes(
  app: FastifyInstance,
  deps: {
    readonly profiles: Pick<ProfileRepository, 'exists'>;
    readonly scheduler: RetrievalScheduler | null;
    /** Enabled, but refused at start-up (#579). */
    readonly unavailable?: boolean;
    readonly targets: Pick<MovieRetrievalTargetRepository, 'ensureMovie' | 'findMovie'>;
  },
): void {
  const off: RetrievalQueueStatus = deps.unavailable
    ? { state: 'unavailable', reason: 'startup_refused', retryAtMs: null }
    : { state: 'not_configured', reason: null, retryAtMs: null };
  for (const action of ['', '/play-intent'] as const)
    app.post(`/profiles/:profileId/retrieval/movies/:tmdbId${action}`, async (request, reply) => {
      const params = movieParams.safeParse(request.params);
      if (!params.success) return reply.code(400).send(invalid(params.error.issues));
      const principal = { accountId: callerOf(request).userId, profileId: params.data.profileId };
      if (!deps.profiles.exists(principal.accountId, principal.profileId))
        return reply.code(404).send(apiError('profile_not_found'));
      const body = requestBody.safeParse(request.body);
      if (!body.success) return reply.code(400).send(invalid(body.error.issues));
      if (!deps.scheduler) return sendStatus(reply, off);
      try {
        if (!deps.scheduler.canRequest(principal))
          return reply.code(403).send(apiError('forbidden'));
        return sendStatus(
          reply,
          await deps.scheduler.requestTarget(
            principal,
            body.data.consumerId,
            {
              existingId: deps.targets.findMovie(params.data.tmdbId),
              create: () => deps.targets.ensureMovie(params.data.tmdbId),
            },
            action === '' ? 'prefetch' : 'early_play',
            true,
          ),
          true,
        );
      } catch (error) {
        if (error instanceof RangeError) return reply.code(400).send(apiError('invalid_request'));
        request.log.warn(
          { event: 'retrieval.scheduler.request_failed' },
          'Retrieval demand unavailable',
        );
        return reply.code(503).send(apiError('internal'));
      }
    });

  app.post(
    '/profiles/:profileId/retrieval/consumers/:consumerId/heartbeat',
    async (request, reply) => {
      const params = consumerParams.safeParse(request.params);
      if (!params.success) return reply.code(400).send(invalid(params.error.issues));
      const principal = { accountId: callerOf(request).userId, profileId: params.data.profileId };
      if (!deps.profiles.exists(principal.accountId, principal.profileId))
        return reply.code(404).send(apiError('profile_not_found'));
      if (request.body !== undefined) return reply.code(400).send(apiError('invalid_request'));
      return reply
        .code(deps.scheduler?.renew(principal, params.data.consumerId) ? 204 : 404)
        .send();
    },
  );

  for (const method of ['GET', 'DELETE', 'POST'] as const)
    app.route({
      method,
      url: `/profiles/:profileId/retrieval/consumers/:consumerId${method === 'POST' ? '/retry' : ''}`,
      handler: async (request, reply) => {
        const params = consumerParams.safeParse(request.params);
        if (!params.success) return reply.code(400).send(invalid(params.error.issues));
        const principal = { accountId: callerOf(request).userId, profileId: params.data.profileId };
        if (!deps.profiles.exists(principal.accountId, principal.profileId))
          return reply.code(404).send(apiError('profile_not_found'));
        if (request.body !== undefined) return reply.code(400).send(apiError('invalid_request'));
        if (!deps.scheduler) return sendStatus(reply, off);
        try {
          const status = deps.scheduler.observe(principal, params.data.consumerId);
          if (!status) return reply.code(404).send(apiError('not_found'));
          // Demand removal remains available after policy revocation and never deletes cached bytes.
          if (method === 'DELETE')
            return reply
              .code((await deps.scheduler.close(principal, params.data.consumerId)) ? 204 : 404)
              .send();
          return sendStatus(
            reply,
            method === 'POST'
              ? await deps.scheduler.retry(principal, params.data.consumerId)
              : status,
          );
        } catch {
          request.log.warn(
            { event: 'retrieval.scheduler.consumer_failed' },
            'Retrieval demand control unavailable',
          );
          return reply.code(503).send(apiError('internal'));
        }
      },
    });
}
