import type {
  RetrievedMovieReadiness,
  RetrievedMovieStart,
  RetrievalQueueStatus,
} from '@popcorntv/shared';
import { RETRIEVAL_CONSUMER_LEASE_MS } from '@popcorntv/shared';
import {
  ApiRequestError,
  prepareRetrievedMovie,
  releaseRetrievedPreparation,
  renewRetrievedPreparation,
  loadRetrievedMovieReadiness,
  startRetrievedMovie,
  sendHeartbeat,
  stopPlayback,
} from '../api.js';

export interface MoviePlaybackApi {
  renew(profileId: string, consumerId: string, signal: AbortSignal): Promise<boolean>;
  prepare(
    profileId: string,
    tmdbId: number,
    consumerId: string,
    intent: 'prefetch' | 'early_play',
    signal: AbortSignal,
  ): Promise<RetrievalQueueStatus>;
  readiness(
    profileId: string,
    tmdbId: number,
    signal: AbortSignal,
  ): Promise<RetrievedMovieReadiness>;
  start(profileId: string, tmdbId: number, signal: AbortSignal): Promise<RetrievedMovieStart>;
  release(profileId: string, consumerId: string): Promise<void>;
  heartbeat(sessionId: string): Promise<void>;
  stop(sessionId: string): Promise<void>;
}

const boundedFetch: typeof fetch = (input, options) =>
  fetch(input, { ...options, signal: AbortSignal.timeout(5000) });

export const moviePlaybackApi: MoviePlaybackApi = {
  renew: (profileId, consumerId, signal) =>
    renewRetrievedPreparation(profileId, consumerId, undefined, signal),
  prepare: (profileId, tmdbId, consumerId, intent, signal) =>
    prepareRetrievedMovie(profileId, tmdbId, consumerId, intent, undefined, signal),
  readiness: (profileId, tmdbId, signal) =>
    loadRetrievedMovieReadiness(profileId, tmdbId, undefined, signal),
  start: (profileId, tmdbId, signal) =>
    startRetrievedMovie(profileId, tmdbId, 0, undefined, signal),
  release: (profileId, consumerId) =>
    releaseRetrievedPreparation(profileId, consumerId, boundedFetch),
  heartbeat: (sessionId) => sendHeartbeat(sessionId, boundedFetch),
  stop: (sessionId) => stopPlayback(sessionId, boundedFetch),
};

export type ReadyMovie = Extract<RetrievedMovieStart, { readonly state: 'ready' }>;
export interface MoviePlaybackSnapshot {
  readonly readiness:
    | RetrievedMovieReadiness
    | { readonly state: 'loading' | 'failed'; readonly fillRatio: 0; readonly retryAtMs: null };
  readonly requested: boolean;
  readonly session: ReadyMovie | null;
}

/**
 * One sheet owns one preparation and at most one player. Polls are serial and abortable;
 * StrictMode subscription replay cannot duplicate a POST or withdraw a live sheet. No
 * library Media/progress identity is fabricated. A late start is stopped after closure.
 */
export function createMoviePlayback(
  profileId: string,
  tmdbId: number,
  api: MoviePlaybackApi = moviePlaybackApi,
) {
  const consumerId = crypto.randomUUID();
  const abort = new AbortController();
  const listeners = new Set<(value: MoviePlaybackSnapshot) => void>();
  let value: MoviePlaybackSnapshot = {
    readiness: { state: 'loading', fillRatio: 0, retryAtMs: null },
    requested: false,
    session: null,
  };
  let users = 0;
  let operation: Promise<void> | undefined;
  let disposing: Promise<void> | undefined;
  let wake: (() => void) | undefined;
  let register = true;
  let registered = false;
  let intent: 'prefetch' | 'early_play' = 'prefetch';
  let version = 0;
  let stopped = false;
  let renewAt = 0;
  const publish = (next: MoviePlaybackSnapshot) => {
    value = next;
    for (const listener of listeners) listener(value);
  };
  const quiet = async (work: () => Promise<void>): Promise<void> => {
    try {
      await work();
    } catch {
      /* log: n/a — best-effort UI cleanup; server leases remain authoritative. */
    }
  };
  const release = () => quiet(() => api.release(profileId, consumerId));
  const wait = (ms?: number): Promise<void> =>
    new Promise((resolve) => {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const finish = () => {
        clearTimeout(timer);
        abort.signal.removeEventListener('abort', finish);
        if (wake === finish) wake = undefined;
        resolve();
      };
      wake = finish;
      abort.signal.addEventListener('abort', finish, { once: true });
      if (ms !== undefined) timer = setTimeout(finish, ms);
      if (abort.signal.aborted) finish();
    });
  const delay = (retryAtMs: number | null) =>
    Math.min(5000, Math.max(2000, (retryAtMs ?? 0) - Date.now()));
  const run = async (): Promise<void> => {
    try {
      while (!abort.signal.aborted) {
        if (stopped || value.session) {
          await wait();
          continue;
        }
        const ticket = version;
        try {
          if (registered && Date.now() >= renewAt) {
            if (!(await api.renew(profileId, consumerId, abort.signal))) {
              registered = false;
              register = true;
            }
            renewAt = Date.now() + RETRIEVAL_CONSUMER_LEASE_MS / 3;
            if (abort.signal.aborted || ticket !== version) continue;
          }
          if (register) {
            const prepared = await api.prepare(profileId, tmdbId, consumerId, intent, abort.signal);
            if (abort.signal.aborted || ticket !== version) {
              await release();
              continue;
            }
            if (['not_configured', 'not_allowed'].includes(prepared.state)) {
              publish({
                ...value,
                readiness: {
                  state: prepared.state === 'not_allowed' ? 'not_allowed' : 'not_configured',
                  fillRatio: 0,
                  retryAtMs: null,
                },
              });
              register = false;
              stopped = true;
              continue;
            }
            if (['busy', 'unavailable', 'stopped'].includes(prepared.state)) {
              publish({
                ...value,
                readiness: {
                  state:
                    prepared.state === 'stopped'
                      ? 'unavailable'
                      : prepared.state === 'busy'
                        ? 'busy'
                        : 'unavailable',
                  fillRatio: 0,
                  retryAtMs: prepared.retryAtMs,
                },
              });
              await wait(delay(prepared.retryAtMs));
              continue;
            }
            registered = true;
            renewAt = Date.now() + RETRIEVAL_CONSUMER_LEASE_MS / 3;
            register = false;
          }
          if (value.requested) {
            const result = await api.start(profileId, tmdbId, abort.signal);
            if (result.state === 'ready') {
              if (abort.signal.aborted || ticket !== version || !value.requested) {
                await quiet(() => api.stop(result.playback.sessionId));
                continue;
              }
              publish({
                ...value,
                session: result,
                readiness: {
                  state: 'buffered',
                  fillRatio: 1,
                  retryAtMs: null,
                  playbackMayPause: result.playbackMayPause,
                },
              });
              registered = false;
              await release();
              continue;
            }
            if (abort.signal.aborted || ticket !== version) continue;
            publish({ ...value, readiness: result });
          } else {
            const result = await api.readiness(profileId, tmdbId, abort.signal);
            if (abort.signal.aborted || ticket !== version) continue;
            publish({ ...value, readiness: result });
          }
          if (['not_configured', 'not_allowed', 'unsupported'].includes(value.readiness.state)) {
            stopped = true;
            registered = false;
            await release();
            continue;
          }
          await wait(delay(value.readiness.retryAtMs));
        } catch (error) {
          if (abort.signal.aborted) break;
          if (ticket !== version) continue;
          publish({
            ...value,
            readiness:
              error instanceof ApiRequestError && error.status === 403
                ? { state: 'not_allowed', fillRatio: 0, retryAtMs: null }
                : { state: 'failed', fillRatio: 0, retryAtMs: null },
          });
          stopped = true;
          registered = false;
          await release();
        }
      }
    } finally {
      // Repeating withdrawal after an ignored abort covers a late accepted preparation.
      const session = value.session;
      if (session) await quiet(() => api.stop(session.playback.sessionId));
      await release();
    }
  };
  const stopPlayer = async (): Promise<void> => {
    version += 1;
    // Keep only readiness observations while the sheet remains open; never re-register
    // preparation automatically after the viewer has explicitly stopped playback.
    stopped = false;
    register = false;
    registered = false;
    const session = value.session;
    publish({ ...value, requested: false, session: null });
    wake?.();
    await Promise.all([
      release(),
      ...(session ? [quiet(() => api.stop(session.playback.sessionId))] : []),
    ]);
  };
  const close = (): Promise<void> => {
    if (!disposing) {
      abort.abort();
      wake?.();
      disposing = (async () => {
        await stopPlayer();
        await operation;
      })();
    }
    return disposing;
  };
  const play = () => {
    if (abort.signal.aborted || value.session) return;
    version += 1;
    stopped = false;
    register = true;
    intent = 'early_play';
    publish({
      ...value,
      requested: true,
      readiness: { state: 'loading', fillRatio: 0, retryAtMs: null },
    });
    wake?.();
  };
  return {
    snapshot: () => value,
    subscribe(listener: (next: MoviePlaybackSnapshot) => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    retain() {
      users += 1;
      operation ??= run();
    },
    release() {
      users = Math.max(0, users - 1);
      queueMicrotask(() => {
        if (users === 0) void close();
      });
    },
    play,
    stopPlayer,
    async restart() {
      const closing = stopPlayer();
      const ticket = version;
      await closing;
      if (ticket === version && !abort.signal.aborted) play();
    },
    retry() {
      if (abort.signal.aborted) return;
      version += 1;
      stopped = false;
      register = !registered;
      publish({ ...value, readiness: { state: 'loading', fillRatio: 0, retryAtMs: null } });
      wake?.();
    },
    close,
  };
}

export type MoviePlayback = ReturnType<typeof createMoviePlayback>;
