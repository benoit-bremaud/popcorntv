import { vi } from 'vitest';
import type { MoviePlaybackApi, ReadyMovie } from './movie-playback.js';

export const READY_MOVIE: ReadyMovie = {
  state: 'ready',
  durationSec: 60,
  playbackMayPause: true,
  playback: {
    mode: 'hls',
    sessionId: '00000000-0000-4000-8000-000000000001',
    url: '/api/playback/sessions/00000000-0000-4000-8000-000000000001/index.m3u8',
    startSec: 0,
    offsetSec: 0,
  },
  subtitle: {
    language: 'fr',
    url: '/api/playback/sessions/00000000-0000-4000-8000-000000000001/captions-fr.vtt',
  },
};

/** Fake transport only; the owned preparation/player state machine remains real. */
export function fakeMoviePlaybackApi() {
  return {
    prepare: vi.fn<MoviePlaybackApi['prepare']>(() =>
      Promise.resolve({
        state: 'retrieving',
        reason: null,
        retryAtMs: null,
      }),
    ),
    renew: vi.fn<MoviePlaybackApi['renew']>(() => Promise.resolve(true)),
    readiness: vi.fn<MoviePlaybackApi['readiness']>(() =>
      Promise.resolve({
        state: 'buffered',
        fillRatio: 1,
        retryAtMs: null,
        playbackMayPause: true,
      }),
    ),
    start: vi.fn<MoviePlaybackApi['start']>(() => Promise.resolve(READY_MOVIE)),
    release: vi.fn<MoviePlaybackApi['release']>(async () => {}),
    heartbeat: vi.fn<MoviePlaybackApi['heartbeat']>(async () => {}),
    stop: vi.fn<MoviePlaybackApi['stop']>(async () => {}),
  };
}
