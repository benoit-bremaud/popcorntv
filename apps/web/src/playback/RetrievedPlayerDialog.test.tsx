import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { MoviePlaybackSnapshot } from './movie-playback.js';
import { RetrievedPlayerDialog } from './RetrievedPlayerDialog.js';
import { fakeMoviePlaybackApi, READY_MOVIE } from './movie-playback-test-fixtures.js';

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});
const ready: MoviePlaybackSnapshot = {
  readiness: { state: 'buffered', fillRatio: 1, retryAtMs: null, playbackMayPause: true },
  requested: true,
  session: READY_MOVIE,
};

it('attaches only the admitted HLS session and French captions, retaining buffered video on failure', async () => {
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  const api = fakeMoviePlaybackApi();
  let fatal: () => void = () => undefined;
  const detach = vi.fn();
  const attach = vi.fn(async (_video: HTMLVideoElement, _url: string, fail: () => void) => {
    fatal = fail;
    return detach;
  });
  const retry = vi.fn(async () => {});
  const view = render(
    <RetrievedPlayerDialog
      title="Synthetic film"
      snapshot={ready}
      api={api}
      onClose={vi.fn()}
      onRetry={retry}
      attach={attach}
    />,
  );
  await waitFor(() => expect(attach).toHaveBeenCalledTimes(1));
  expect(attach.mock.calls[0]?.[1]).toBe(READY_MOVIE.playback.url);
  const video = screen.getByLabelText('Synthetic film');
  const caption = video.querySelector('track');
  expect(caption).toHaveAttribute('src', READY_MOVIE.subtitle.url);
  expect(caption).toHaveAttribute('srclang', 'fr');
  expect(caption).toHaveAttribute('default');
  act(() => fatal());
  expect(screen.getByText(/Buffered video can finish/)).toBeInTheDocument();
  expect(screen.getByLabelText('Synthetic film')).toBe(video);
  expect(api.stop).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Play from beginning' }));
  await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  view.unmount();
  expect(detach).toHaveBeenCalledTimes(1);
});

it('disposes late media attachment after unmount', async () => {
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  let finish: (cleanup: () => void) => void = () => undefined;
  const attach = vi.fn(
    async () =>
      new Promise<() => void>((resolve) => {
        finish = resolve;
      }),
  );
  const detach = vi.fn();
  const view = render(
    <RetrievedPlayerDialog
      title="Film"
      snapshot={ready}
      api={fakeMoviePlaybackApi()}
      onClose={vi.fn()}
      onRetry={async () => {}}
      attach={attach}
    />,
  );
  view.unmount();
  await act(async () => {
    finish(detach);
  });
  expect(detach).toHaveBeenCalledTimes(1);
});

it('bounds heartbeats to one outstanding call and clears them when the player leaves', async () => {
  vi.useFakeTimers();
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  const api = fakeMoviePlaybackApi();
  let beat: () => void = () => undefined;
  api.heartbeat.mockImplementationOnce(
    async () =>
      new Promise<void>((resolve) => {
        beat = resolve;
      }),
  );
  const view = render(
    <RetrievedPlayerDialog
      title="Film"
      snapshot={ready}
      api={api}
      onClose={vi.fn()}
      onRetry={async () => {}}
      attach={async () => () => {}}
    />,
  );
  await act(async () => {
    await vi.advanceTimersByTimeAsync(60_000);
  });
  expect(api.heartbeat).toHaveBeenCalledTimes(1);
  await act(async () => {
    beat();
    await vi.advanceTimersByTimeAsync(20_000);
  });
  expect(api.heartbeat).toHaveBeenCalledTimes(2);
  view.unmount();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(api.heartbeat).toHaveBeenCalledTimes(2);
});

it('shows preparation progress and permission failures without exposing a video URL', () => {
  const api = fakeMoviePlaybackApi();
  const view = render(
    <RetrievedPlayerDialog
      title="Film"
      snapshot={{
        requested: true,
        session: null,
        readiness: { state: 'waiting', fillRatio: 0.4, retryAtMs: null },
      }}
      api={api}
      onClose={vi.fn()}
      onRetry={async () => {}}
    />,
  );
  expect(screen.getByRole('progressbar', { name: 'Playback preparation' })).toHaveAttribute(
    'value',
    '0.4',
  );
  expect(view.container.querySelector('video')).toBeNull();
  view.rerender(
    <RetrievedPlayerDialog
      title="Film"
      snapshot={{
        requested: true,
        session: null,
        readiness: { state: 'not_allowed', fillRatio: 0, retryAtMs: null },
      }}
      api={api}
      onClose={vi.fn()}
      onRetry={async () => {}}
    />,
  );
  expect(screen.getByText('This profile cannot play this film.')).toBeInTheDocument();
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
});
