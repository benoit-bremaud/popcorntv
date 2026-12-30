import { afterEach, expect, it, vi } from 'vitest';
import type { RetrievedMovieStart, RetrievalQueueStatus } from '@popcorntv/shared';
import { ApiRequestError } from '../api.js';
import { createMoviePlayback, moviePlaybackApi } from './movie-playback.js';
import type { MoviePlayback } from './movie-playback.js';
import { fakeMoviePlaybackApi, READY_MOVIE } from './movie-playback-test-fixtures.js';

const owners: MoviePlayback[] = [];
afterEach(async () => {
  for (const owner of owners.splice(0)) await owner.close();
  vi.useRealTimers();
});
function fixture(profileId = 'p1', tmdbId = 603) {
  vi.useFakeTimers();
  const api = fakeMoviePlaybackApi();
  const owner = createMoviePlayback(profileId, tmdbId, api);
  owners.push(owner);
  return { api, owner, flush: () => vi.advanceTimersByTimeAsync(0) };
}

it('prefetches on sheet open, polls readiness serially and opens no player before a click', async () => {
  const h = fixture();
  h.api.readiness.mockResolvedValueOnce({ state: 'waiting', fillRatio: 0.25, retryAtMs: null });
  h.owner.retain();
  await h.flush();
  expect(h.api.prepare).toHaveBeenCalledTimes(1);
  expect(h.api.prepare.mock.calls[0]?.slice(0, 4)).toEqual([
    'p1',
    603,
    expect.any(String),
    'prefetch',
  ]);
  expect(h.owner.snapshot().readiness).toMatchObject({ state: 'waiting', fillRatio: 0.25 });
  expect(h.api.start).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(2000);
  expect(h.owner.snapshot().readiness.state).toBe('buffered');
  expect(h.api.start).not.toHaveBeenCalled();
  h.owner.play();
  await h.flush();
  expect(h.api.prepare.mock.calls[1]?.[3]).toBe('early_play');
  expect(h.api.start).toHaveBeenCalledTimes(1);
  expect(h.owner.snapshot().session).toEqual(READY_MOVIE);
  expect(h.api.release).toHaveBeenCalledWith('p1', h.api.prepare.mock.calls[0]?.[2]);
  await h.owner.stopPlayer();
  expect(h.api.stop).toHaveBeenCalledWith(READY_MOVIE.playback.sessionId);
  const count = h.api.prepare.mock.calls.length;
  await vi.advanceTimersByTimeAsync(10_000);
  expect(h.api.prepare).toHaveBeenCalledTimes(count);
});

it('keeps one browser consumer through StrictMode replay and renews its live lease', async () => {
  const h = fixture();
  h.owner.retain();
  h.owner.release();
  h.owner.retain();
  await h.flush();
  expect(h.api.prepare).toHaveBeenCalledTimes(1);
  expect(h.api.release).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(h.api.renew).toHaveBeenCalledWith(
    'p1',
    h.api.prepare.mock.calls[0]?.[2],
    expect.any(AbortSignal),
  );
  h.api.renew.mockResolvedValueOnce(false);
  await vi.advanceTimersByTimeAsync(20_000);
  expect(h.api.prepare).toHaveBeenCalledTimes(2);
});

it('compensates a late preparation after sheet closure and ignores its stale readiness', async () => {
  const h = fixture();
  let resolve: (value: RetrievalQueueStatus) => void = () => undefined;
  h.api.prepare.mockImplementation(
    async () =>
      new Promise<RetrievalQueueStatus>((done) => {
        resolve = done;
      }),
  );
  h.owner.retain();
  await h.flush();
  const closing = h.owner.close();
  expect(h.api.prepare.mock.calls[0]?.[4].aborted).toBe(true);
  resolve({ state: 'retrieving', reason: null, retryAtMs: null });
  await closing;
  expect(h.api.release).toHaveBeenCalledWith('p1', h.api.prepare.mock.calls[0]?.[2]);
  expect(h.api.readiness).not.toHaveBeenCalled();
  expect(h.api.start).not.toHaveBeenCalled();
});

it('stops a late opened session after the viewer closes during preparation', async () => {
  const h = fixture();
  let resolve: (value: RetrievedMovieStart) => void = () => undefined;
  h.api.start.mockImplementation(
    async () =>
      new Promise<RetrievedMovieStart>((done) => {
        resolve = done;
      }),
  );
  h.owner.retain();
  await h.flush();
  h.owner.play();
  await h.flush();
  await h.owner.stopPlayer();
  resolve(READY_MOVIE);
  await h.flush();
  expect(h.api.stop).toHaveBeenCalledWith(READY_MOVIE.playback.sessionId);
  expect(h.owner.snapshot().session).toBeNull();
  expect(h.owner.snapshot().requested).toBe(false);
});

it('fences a restart when the viewer closes while its stop acknowledgement is pending', async () => {
  const h = fixture();
  h.owner.retain();
  await h.flush();
  h.owner.play();
  await h.flush();
  let stopped: () => void = () => undefined;
  h.api.stop.mockImplementationOnce(
    async () =>
      new Promise<void>((done) => {
        stopped = done;
      }),
  );
  const restarting = h.owner.restart();
  await h.owner.stopPlayer();
  stopped();
  await restarting;
  await h.flush();
  expect(h.api.start).toHaveBeenCalledTimes(1);
  expect(h.owner.snapshot().requested).toBe(false);
});

it('retries transport failures explicitly without mixing profile/consumer identities', async () => {
  const h = fixture();
  h.api.prepare.mockRejectedValueOnce(new Error('offline'));
  h.owner.retain();
  await h.flush();
  expect(h.owner.snapshot().readiness.state).toBe('failed');
  h.owner.retry();
  await h.flush();
  expect(h.owner.snapshot().readiness.state).toBe('buffered');
  const other = fixture('p2', 604);
  other.owner.retain();
  await other.flush();
  expect(other.api.prepare.mock.calls[0]?.slice(0, 2)).toEqual(['p2', 604]);
  expect(other.api.prepare.mock.calls[0]?.[2]).not.toBe(h.api.prepare.mock.calls[0]?.[2]);
  await h.owner.close();
  expect(other.api.release).not.toHaveBeenCalled();
});

it('starts only after early play when a click races prefetch registration', async () => {
  const h = fixture();
  h.owner.retain();
  queueMicrotask(() => h.owner.play());
  await h.flush();
  expect(h.api.prepare.mock.calls.map((call) => call[3])).toEqual(['prefetch', 'early_play']);
  expect(h.api.start).toHaveBeenCalledTimes(1);
  expect(h.api.prepare.mock.invocationCallOrder[1]).toBeLessThan(
    h.api.start.mock.invocationCallOrder[0] ?? 0,
  );
  expect(h.api.stop).not.toHaveBeenCalled();
});

it('does not delay a play request made when readiness is published', async () => {
  const h = fixture();
  h.api.readiness.mockResolvedValueOnce({ state: 'waiting', fillRatio: 0.25, retryAtMs: null });
  h.owner.subscribe(({ readiness }) => {
    if (readiness.state === 'waiting') queueMicrotask(() => h.owner.play());
  });
  h.owner.retain();
  await h.flush();
  expect(h.api.start).toHaveBeenCalledTimes(1);
  expect(h.owner.snapshot().session).toEqual(READY_MOVIE);
});

it.each([
  ['busy', 'busy', 60_000, 5000],
  ['unavailable', 'unavailable', 3000, 3000],
  ['stopped', 'unavailable', -100, 2000],
] as const)(
  'bounds the retry delay for a %s queue without starting playback',
  async (state, shown, offset, delay) => {
    const h = fixture();
    h.api.prepare.mockResolvedValueOnce({ state, reason: null, retryAtMs: Date.now() + offset });
    h.owner.retain();
    await vi.advanceTimersByTimeAsync(delay - 1);
    expect(h.owner.snapshot().readiness.state).toBe(shown);
    expect(h.api.prepare).toHaveBeenCalledOnce();
    expect(h.api.readiness).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(h.api.prepare).toHaveBeenCalledTimes(2);
    expect(h.owner.snapshot().readiness.state).toBe('buffered');
    expect(h.api.start).not.toHaveBeenCalled();
  },
);

it('stops polling when the server runs without retrieval, even after a closed player (#579)', async () => {
  const h = fixture();
  h.api.prepare.mockResolvedValue({
    state: 'unavailable',
    reason: 'startup_refused',
    retryAtMs: null,
  });
  h.api.readiness.mockResolvedValue({ state: 'unavailable', fillRatio: 0, retryAtMs: null });
  h.owner.retain();
  h.owner.play();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(h.owner.snapshot().readiness.state).toBe('unavailable');
  // The sheet asked once, then the early click asked once: no poll in one minute.
  expect(h.api.prepare.mock.calls.map((call) => call[3])).toEqual(['prefetch', 'early_play']);
  await h.owner.stopPlayer();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(h.api.readiness.mock.calls.length).toBeLessThanOrEqual(1);
  expect(h.api.start).not.toHaveBeenCalled();
});

it('prepares again on an explicit retry once the server has its retrieval back (#579)', async () => {
  const h = fixture();
  h.api.prepare.mockResolvedValueOnce({
    state: 'unavailable',
    reason: 'startup_refused',
    retryAtMs: null,
  });
  h.owner.retain();
  await h.flush();
  expect(h.owner.snapshot().retrievalOff).toBe(true);
  h.owner.play();
  await h.flush();
  expect(h.owner.snapshot()).toMatchObject({ retrievalOff: false, session: READY_MOVIE });
});

it('follows the film again after a closed player once the server has its retrieval back (#579)', async () => {
  const h = fixture();
  h.api.prepare.mockResolvedValue({
    state: 'unavailable',
    reason: 'startup_refused',
    retryAtMs: null,
  });
  h.api.readiness.mockResolvedValueOnce({ state: 'waiting', fillRatio: 0.25, retryAtMs: null });
  h.owner.retain();
  await h.flush();
  await h.owner.stopPlayer();
  await h.flush();
  expect(h.owner.snapshot()).toMatchObject({
    retrievalOff: false,
    readiness: { state: 'waiting', fillRatio: 0.25 },
  });
  await vi.advanceTimersByTimeAsync(2000);
  expect(h.owner.snapshot().readiness.state).toBe('buffered');
});

it('withdraws the consumer on a forbidden start and stops polling', async () => {
  const h = fixture();
  h.api.start.mockRejectedValueOnce(new ApiRequestError('/playback', 403));
  h.owner.retain();
  await h.flush();
  h.owner.play();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(h.owner.snapshot()).toMatchObject({ session: null, readiness: { state: 'not_allowed' } });
  expect(h.api.release).toHaveBeenCalledWith('p1', h.api.prepare.mock.calls[0]?.[2]);
  expect(h.api.start).toHaveBeenCalledOnce();
  expect(h.api.renew).not.toHaveBeenCalled();
});

it('halts unsupported playback until an explicit retry', async () => {
  const h = fixture();
  h.api.start.mockResolvedValueOnce({ state: 'unsupported', fillRatio: 0, retryAtMs: null });
  h.owner.retain();
  await h.flush();
  h.owner.play();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(h.owner.snapshot().readiness.state).toBe('unsupported');
  expect(h.api.release).toHaveBeenCalledOnce();
  expect(h.api.start).toHaveBeenCalledOnce();
  h.owner.retry();
  await h.flush();
  expect(h.owner.snapshot().session).toEqual(READY_MOVIE);
});

it('ignores a late refusal of a cancelled start while the sheet stays open', async () => {
  const h = fixture();
  let resolve: (value: RetrievedMovieStart) => void = () => undefined;
  h.api.start.mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  h.owner.retain();
  await h.flush();
  h.owner.play();
  await h.flush();
  await h.owner.stopPlayer();
  const states: string[] = [];
  h.owner.subscribe((value) => states.push(value.readiness.state));
  resolve({ state: 'not_allowed', fillRatio: 0, retryAtMs: null });
  await h.flush();
  expect(states).not.toContain('not_allowed');
  expect(h.owner.snapshot()).toMatchObject({
    requested: false,
    session: null,
    readiness: { state: 'buffered' },
  });
  expect(h.api.start).toHaveBeenCalledOnce();
});

it('does not publish an old readiness reply over a new play request', async () => {
  const h = fixture();
  h.api.readiness.mockImplementationOnce(async () => {
    h.owner.play();
    return { state: 'unsupported', fillRatio: 0, retryAtMs: null };
  });
  const states: string[] = [];
  h.owner.subscribe((value) => states.push(value.readiness.state));
  h.owner.retain();
  await h.flush();
  expect(states).not.toContain('unsupported');
  expect(h.owner.snapshot().readiness.state).toBe('buffered');
  expect(h.owner.snapshot().session).toEqual(READY_MOVIE);
});

it('does not re-register after closing during a rejected lease renewal', async () => {
  const h = fixture();
  let resolve: (accepted: boolean) => void = () => undefined;
  const renewal = new Promise<boolean>((done) => {
    resolve = done;
  });
  h.api.renew.mockReturnValueOnce(renewal);
  h.owner.retain();
  await vi.advanceTimersByTimeAsync(20_000);
  const observations = h.api.readiness.mock.calls.length;
  const closing = h.owner.close();
  resolve(false);
  await closing;
  expect(h.api.renew).toHaveBeenCalledOnce();
  expect(h.api.readiness).toHaveBeenCalledTimes(observations);
  expect(h.api.prepare).toHaveBeenCalledOnce();
  expect(h.api.start).not.toHaveBeenCalled();
});

it('bounds heartbeat and cleanup requests independently when the network fails', async () => {
  const request = vi.fn<typeof fetch>().mockRejectedValue(new TypeError('offline'));
  vi.stubGlobal('fetch', request);
  const timeout = vi.spyOn(AbortSignal, 'timeout');
  try {
    await moviePlaybackApi.heartbeat('session');
    await moviePlaybackApi.stop('session');
    await moviePlaybackApi.release('profile', 'consumer');
    expect(request).toHaveBeenCalledTimes(3);
    const signals = request.mock.calls.map(([, options]) => options?.signal);
    expect(new Set(signals).size).toBe(3);
    for (const [index, signal] of signals.entries()) {
      expect(timeout).toHaveBeenNthCalledWith(index + 1, 5000);
      expect(signal).toBe(timeout.mock.results[index]?.value);
    }
  } finally {
    timeout.mockRestore();
    vi.unstubAllGlobals();
  }
});

it.each(['not_allowed', 'not_configured'] as const)(
  'ends polling on %s preparation and lets a detached listener stay silent',
  async (state) => {
    const h = fixture();
    h.api.prepare.mockResolvedValueOnce({ state, reason: null, retryAtMs: null });
    const listener = vi.fn();
    const unsubscribe = h.owner.subscribe(listener);
    h.owner.retain();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(h.owner.snapshot().readiness.state).toBe(state);
    expect(h.api.prepare).toHaveBeenCalledOnce();
    expect(h.api.readiness).not.toHaveBeenCalled();
    expect(h.api.start).not.toHaveBeenCalled();
    expect(listener).toHaveBeenCalled();
    unsubscribe();
    listener.mockClear();
    h.owner.play();
    await h.flush();
    expect(h.owner.snapshot().session).toEqual(READY_MOVIE);
    expect(listener).not.toHaveBeenCalled();
  },
);

it('releases a registered consumer once when the sheet closes (#651)', async () => {
  const h = fixture();
  h.owner.retain();
  await h.flush();

  await h.owner.close();

  expect(h.api.release).toHaveBeenCalledExactlyOnceWith('p1', h.api.prepare.mock.calls[0]?.[2]);
});

it('sends no second release after a player that already gave its consumer back (#651)', async () => {
  const h = fixture();
  h.owner.retain();
  await h.flush();
  h.owner.play();
  await h.flush();
  expect(h.api.release).toHaveBeenCalledOnce();

  await h.owner.close();

  expect(h.api.release).toHaveBeenCalledOnce();
});

it.each([
  { state: 'not_configured', reason: null },
  { state: 'not_allowed', reason: null },
  { state: 'unavailable', reason: 'startup_refused' },
  { state: 'busy', reason: null },
] as const)(
  'releases nothing when the server registered nothing: $state (#651)',
  async (refusal) => {
    const h = fixture();
    h.api.prepare.mockResolvedValue({ ...refusal, retryAtMs: null });
    h.owner.retain();
    await h.flush();

    await h.owner.close();

    expect(h.api.release).not.toHaveBeenCalled();
  },
);

it.each([
  { answer: 'forbidden', status: 403, releases: 0 },
  { answer: 'failed on the server', status: 503, releases: 1 },
  { answer: 'lost', status: null, releases: 1 },
])(
  'releases $releases time(s) after a preparation $answer (#651)',
  async ({ status, releases }) => {
    const h = fixture();
    h.api.prepare.mockRejectedValue(new ApiRequestError('/retrieval', status));
    h.owner.retain();
    await h.flush();

    await h.owner.close();

    expect(h.api.release).toHaveBeenCalledTimes(releases);
  },
);

it('releases again when a second preparation was in flight at closing (#651)', async () => {
  const h = fixture();
  h.owner.retain();
  await h.flush();
  h.api.prepare.mockImplementationOnce(
    (_profile, _film, _consumer, _intent, signal) =>
      new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new Error('aborted')));
      }),
  );
  h.owner.play();
  await h.flush();

  await h.owner.close();

  // The first ends the known demand, the second one that may have been recorded after it.
  expect(h.api.release).toHaveBeenCalledTimes(2);
});

it('releases nothing once the server dropped the lease and refused a new one (#651)', async () => {
  const h = fixture();
  h.owner.retain();
  await h.flush();
  h.api.renew.mockResolvedValueOnce(false);
  h.api.prepare.mockResolvedValueOnce({ state: 'not_configured', reason: null, retryAtMs: null });
  await vi.advanceTimersByTimeAsync(20_000);
  expect(h.api.prepare).toHaveBeenCalledTimes(2);

  await h.owner.close();

  expect(h.api.release).not.toHaveBeenCalled();
});

it('releases once a preparation aborted in flight, which the server may have accepted (#651)', async () => {
  const h = fixture();
  h.api.prepare.mockImplementation(
    (_profile, _film, _consumer, _intent, signal) =>
      new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new Error('aborted')));
      }),
  );
  h.owner.retain();
  await h.flush();

  await h.owner.close();

  expect(h.api.release).toHaveBeenCalledOnce();
});

it('releases a preparation accepted after the player was stopped, sheet still open (#651)', async () => {
  const h = fixture();
  let accept: (value: RetrievalQueueStatus) => void = () => undefined;
  h.api.prepare.mockImplementationOnce(
    () =>
      new Promise((done) => {
        accept = done;
      }),
  );
  h.owner.retain();
  await h.flush();
  await h.owner.stopPlayer();
  expect(h.api.release).not.toHaveBeenCalled();

  accept({ state: 'retrieving', reason: null, retryAtMs: null });
  await h.flush();
  expect(h.api.release).toHaveBeenCalledOnce();

  await h.owner.close();
  expect(h.api.release).toHaveBeenCalledOnce();
});
