import { open } from 'node:fs/promises';
import type { FileHandle } from 'node:fs/promises';
import type { FastifyInstance, FastifyRequest } from 'fastify';
import { z } from 'zod';
import { directPlayMime, effectiveAudioIndex } from '@popcorntv/shared';
import type { PlaybackStart } from '@popcorntv/shared';
import { apiError, callerOf, invalid, MEDIA_ROUTE } from '../http.js';
import { MAX_POSITION_SEC } from '../progress/routes.js';
import type { LibraryRepository } from '../library/repository.js';
import { withFilmTime } from './film-time-playlist.js';
import { PLAYLIST_NAME, RETRIEVED_SUBTITLE_NAME } from './ffmpeg-args.js';
import { confinedPath } from './routes.js';
import type { SessionManager } from './session-manager.js';

/** What the session routes need; built by `buildApp`. */
export interface SessionRoutesDeps {
  readonly repository: LibraryRepository;
  readonly sessions: SessionManager;
  readonly mediaRoot: string;
}

const startBody = z.object({
  mediaId: z.uuid(),
  directPlay: z.boolean(),
  startSec: z.int().min(0).max(MAX_POSITION_SEC).default(0),
  audioIndex: z.int().min(0).max(99).default(0),
});
const sessionParams = z.object({ id: z.uuid() });
const fileParams = z.object({ id: z.uuid(), file: z.string() });

const START_ERRORS = {
  busy: { status: 503, code: 'transcode_busy' },
  failed: { status: 502, code: 'transcode_failed' },
  not_playable: { status: 422, code: 'not_playable' },
} as const;

async function openOrNull(path: string): Promise<FileHandle | null> {
  try {
    return await open(path);
  } catch {
    // log: n/a — a segment not written yet answers 404; the player retries
    return null;
  }
}

async function readAndClose(handle: FileHandle): Promise<string> {
  try {
    return await handle.readFile('utf8');
  } finally {
    await handle.close();
  }
}

/**
 * UC5 sessions (spec hls-transcode, ADR-0006): `POST /playback/sessions` (200 direct |
 * 201 hls | 400 | 404 `media_not_found` | 422 `not_playable` | 502 `transcode_failed` |
 * 503 `transcode_busy` when no slot may be taken over, spec R5b), the playlist and segment
 * files, the heartbeat and `DELETE`.
 * UC6 (ADR-0007): the body's optional `startSec` resumes there (start over at or past the
 * end) and both answers carry `offsetSec`, the media time the converted part starts at.
 * The playlist is served in the film's time (ADR-0055): the part before `offsetSec` is a gap.
 */
export function registerSessionRoutes(app: FastifyInstance, deps: SessionRoutesDeps): void {
  /** Another user's session answers like an unknown one (spec auth R10). */
  const owned = (request: FastifyRequest, id: string) =>
    deps.sessions.ownedBy(id, callerOf(request).userId);

  app.post('/playback/sessions', async (request, reply) => {
    const body = startBody.safeParse(request.body);
    if (!body.success) return reply.code(400).send(invalid(body.error.issues));
    const { mediaId, audioIndex } = body.data;
    const stored = deps.repository.findMediaFile(mediaId);
    if (stored === null) return reply.code(404).send(apiError('media_not_found'));
    // At or past the end, FFmpeg would write nothing and hold a slot: start over instead.
    const pastEnd = stored.durationSec !== null && body.data.startSec >= stored.durationSec;
    const startSec = pastEnd ? 0 : body.data.startSec;
    const streams = deps.repository.findMediaStreams(mediaId);
    // Only the default track plays directly: the browser cannot pick another (ADR-0019).
    // An index past the last track falls back to the first, so it needs no HLS either.
    const defaultTrack = effectiveAudioIndex(streams, audioIndex) === 0;
    const directPlay = body.data.directPlay && defaultTrack;

    // The browser's answer counts only for a file the shared rule calls direct-playable.
    const mime = directPlay ? directPlayMime({ relativePath: stored.filePath, streams }) : null;
    // Why a film transcodes is the first question asked of the logs (spec logging R5).
    request.log.info(
      {
        event: 'playback.decision',
        mediaId,
        mode: mime === null ? 'hls' : 'direct',
        browserDirect: body.data.directPlay,
        defaultTrack,
        startSec,
      },
      'playback mode chosen',
    );
    if (mime !== null) {
      const direct: PlaybackStart = {
        mode: 'direct',
        url: `/media/${mediaId}/file`,
        mime,
        startSec,
        offsetSec: 0,
      };
      return reply.code(200).send(direct);
    }

    const input = await confinedPath(stored.filePath, stored.rootPath, deps.mediaRoot);
    if (input === null) return reply.code(404).send(apiError('media_not_found'));
    const result = await deps.sessions.open(
      callerOf(request),
      input,
      streams,
      startSec,
      audioIndex,
    );
    if (result.kind !== 'ready') {
      const { status, code } = START_ERRORS[result.kind];
      return reply.code(status).send(apiError(code));
    }
    const hls: PlaybackStart = {
      mode: 'hls',
      sessionId: result.id,
      url: `/playback/sessions/${result.id}/${PLAYLIST_NAME}`,
      startSec,
      offsetSec: result.offsetSec,
    };
    return reply.code(201).send(hls);
  });

  app.post('/playback/sessions/:id/heartbeat', MEDIA_ROUTE, async (request, reply) => {
    const params = sessionParams.safeParse(request.params);
    if (!params.success) return reply.code(400).send(invalid(params.error.issues));
    if (!owned(request, params.data.id) || !deps.sessions.touch(params.data.id)) {
      return reply.code(404).send(apiError('session_not_found'));
    }
    return reply.code(204).send();
  });

  app.delete('/playback/sessions/:id', async (request, reply) => {
    const params = sessionParams.safeParse(request.params);
    if (!params.success) return reply.code(400).send(invalid(params.error.issues));
    if (!owned(request, params.data.id)) {
      return reply.code(404).send(apiError('session_not_found'));
    }
    const confirmed = await deps.sessions.close(params.data.id);
    // Withdrawal succeeded even when resource drainage has not yet been confirmed.
    return reply.code(confirmed ? 204 : 202).send();
  });

  app.get('/playback/sessions/:id/:file', MEDIA_ROUTE, async (request, reply) => {
    const params = fileParams.safeParse(request.params);
    if (!params.success) return reply.code(400).send(invalid(params.error.issues));
    const { id, file } = params.data;
    if (!owned(request, id) || !deps.sessions.touch(id)) {
      return reply.code(404).send(apiError('session_not_found'));
    }
    const path = deps.sessions.filePath(id, file);
    if (path === null) return reply.code(404).send(apiError('segment_not_found'));
    // Read now: a close during the reads below forgets it.
    const offsetSec = deps.sessions.offsetSec(id);
    const handle = await openOrNull(path);
    // Not written yet, or removed by a concurrent close.
    if (handle === null) return reply.code(404).send(apiError('segment_not_found'));
    reply.code(200).header('Cache-Control', 'no-store');
    if (file === PLAYLIST_NAME) {
      const written = await readAndClose(handle);
      return reply
        .header('Content-Type', 'application/vnd.apple.mpegurl')
        .send(withFilmTime(written, offsetSec));
    }
    const captions = file === RETRIEVED_SUBTITLE_NAME;
    return reply
      .header('Content-Type', captions ? 'text/vtt; charset=utf-8' : 'video/mp2t')
      .send(handle.createReadStream());
  });
}
