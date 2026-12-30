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
  /** The server runs without retrieval until its next start (#579): asking again is useless. */
  readonly retrievalOff?: boolean;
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
  /** Its lease is live and to be renewed. */
  let registered = false;
  /** The server may still hold the consumer: a release is owed. */
  let held = false;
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
  const release = async (): Promise<void> => {
    if (!held) return;
    held = false;
    await quiet(() => api.release(profileId, consumerId));
  };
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
  const stale = (ticket: number): boolean => abort.signal.aborted || ticket !== version;
  const leaseRenewal = (): number => Date.now() + RETRIEVAL_CONSUMER_LEASE_MS / 3;
  const renewLease = async (): Promise<void> => {
    if (!(await api.renew(profileId, consumerId, abort.signal))) {
      registered = false;
      held = false;
      register = true;
    }
    renewAt = leaseRenewal();
  };
  // Each step below answers whether the current pass may go on.
  const registerDemand = async (ticket: number): Promise<boolean> => {
    let prepared: RetrievalQueueStatus;
    try {
      prepared = await api.prepare(profileId, tmdbId, consumerId, intent, abort.signal);
    } catch (error) {
      // Aborted or lost: the server may have accepted it all the same. A 4xx is a sure refusal.
      const status = error instanceof ApiRequestError ? error.status : null;
      if (status === null || status < 400 || status >= 500) held = true;
      throw error;
    }
    const { state, retryAtMs } = prepared;
    const retrievalOff = state === 'unavailable' && prepared.reason === 'startup_refused';
    const refused = state === 'not_configured' || state === 'not_allowed' || retrievalOff;
    // `busy` is answered before the consumer is recorded; an earlier one stays held.
    if (!refused && state !== 'busy') held = true;
    if (stale(ticket)) {
      // Also covers a preparation accepted after the sheet or the player was closed.
      await release();
      return false;
    }
    if (refused) {
      publish({ ...value, retrievalOff, readiness: { state, fillRatio: 0, retryAtMs: null } });
      register = false;
      stopped = true;
      return false;
    }
    if (state === 'busy' || state === 'unavailable' || state === 'stopped') {
      publish({
        ...value,
        retrievalOff,
        readiness: { state: state === 'busy' ? 'busy' : 'unavailable', fillRatio: 0, retryAtMs },
      });
      await wait(delay(retryAtMs));
      return false;
    }
    registered = true;
    renewAt = leaseRenewal();
    register = false;
    if (value.retrievalOff) publish({ ...value, retrievalOff: false });
    return true;
  };
  const startPlayer = async (ticket: number): Promise<boolean> => {
    const result = await api.start(profileId, tmdbId, abort.signal);
    if (result.state !== 'ready') {
      if (stale(ticket)) return false;
      publish({ ...value, readiness: result });
      return true;
    }
    if (stale(ticket) || !value.requested) {
      await quiet(() => api.stop(result.playback.sessionId));
      return false;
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
    return false;
  };
  const observeReadiness = async (ticket: number): Promise<boolean> => {
    const result = await api.readiness(profileId, tmdbId, abort.signal);
    if (stale(ticket)) return false;
    // Any other answer proves that the server has its retrieval back.
    const retrievalOff = value.retrievalOff === true && result.state === 'unavailable';
    publish({ ...value, retrievalOff, readiness: result });
    return true;
  };
  const halt = async (): Promise<void> => {
    stopped = true;
    registered = false;
    await release();
  };
  const advance = async (ticket: number): Promise<void> => {
    if (registered && Date.now() >= renewAt) {
      await renewLease();
      if (stale(ticket)) return;
    }
    if (register && !(await registerDemand(ticket))) return;
    if (stale(ticket)) return;
    const observed = value.requested ? await startPlayer(ticket) : await observeReadiness(ticket);
    if (!observed || stale(ticket)) return;
    if (
      value.retrievalOff ||
      ['not_configured', 'not_allowed', 'unsupported'].includes(value.readiness.state)
    )
      await halt();
    else await wait(delay(value.readiness.retryAtMs));
  };
  const fail = async (error: unknown): Promise<void> => {
    const refused = error instanceof ApiRequestError && error.status === 403;
    publish({
      ...value,
      readiness: { state: refused ? 'not_allowed' : 'failed', fillRatio: 0, retryAtMs: null },
    });
    await halt();
  };
  const run = async (): Promise<void> => {
    try {
      while (!abort.signal.aborted) {
        if (stopped || value.session) {
          await wait(); // NOSONAR — Suspend polling until the session can resume.
          continue;
        }
        const ticket = version;
        try {
          await advance(ticket); // NOSONAR: polls are serial by design
        } catch (error) {
          if (!stale(ticket)) await fail(error); // NOSONAR: polls are serial by design
        }
      }
    } finally {
      // Sent only if a preparation was still in flight when the sheet closed.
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
