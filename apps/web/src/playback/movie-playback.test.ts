import { afterEach, expect, it, vi } from 'vitest';
import type { RetrievedMovieStart, RetrievalQueueStatus } from '@popcorntv/shared';
import { createMoviePlayback } from './movie-playback.js';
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
