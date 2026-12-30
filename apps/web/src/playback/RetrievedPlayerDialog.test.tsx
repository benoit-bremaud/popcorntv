import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { MoviePlaybackSnapshot } from './movie-playback.js';
import { RetrievedPlayerDialog } from './RetrievedPlayerDialog.js';
import type { attachHls, HlsSource } from './hls-source.js';
import { fakeMoviePlaybackApi, READY_MOVIE } from './movie-playback-test-fixtures.js';

afterEach(() => {
  // Unmount while pause() is still mocked; the global cleanup runs after this hook.
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
type Attach = typeof attachHls;
const SOURCE: HlsSource = { hold: () => undefined, detach: () => undefined };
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
  const attach = vi.fn<Attach>(async (_video, _stream, { onFatal }) => {
    fatal = onFatal;
    return { ...SOURCE, detach };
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
  expect(attach.mock.calls[0]?.[1]).toEqual({
    url: READY_MOVIE.playback.url,
    startSec: 0,
    offsetSec: 0,
    durationSec: READY_MOVIE.durationSec,
  });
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
  let finish: (source: HlsSource) => void = () => undefined;
  const attach = vi.fn(
    async () =>
      new Promise<HlsSource>((resolve) => {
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
    finish({ ...SOURCE, detach });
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
      attach={async () => SOURCE}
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

function renderSession() {
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  const retry = vi.fn(async () => {});
  const attach = vi.fn<Attach>(async () => SOURCE);
  render(
    <RetrievedPlayerDialog
      title="Film"
      snapshot={ready}
      api={fakeMoviePlaybackApi()}
      onClose={vi.fn()}
      onRetry={retry}
      attach={attach}
    />,
  );
  return { video: screen.getByLabelText('Film'), retry, attach };
}

it('resumes buffered playback after a stall without restarting the film', () => {
  const { video, retry, attach } = renderSession();
  fireEvent.waiting(video);
  expect(screen.getByText('Waiting for more video…')).toBeInTheDocument();
  fireEvent.playing(video);
  expect(screen.queryByText('Waiting for more video…')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Play from beginning' })).not.toBeInTheDocument();
  expect(screen.getByLabelText('Film')).toBe(video);
  expect(attach).toHaveBeenCalledOnce();
  expect(retry).not.toHaveBeenCalled();
});

it('keeps an explicit restart available after a media error followed by a playing event', async () => {
  const { video, retry } = renderSession();
  fireEvent.error(video);
  fireEvent.playing(video);
  expect(screen.getByText(/Playback was interrupted/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Play from beginning' }));
  await waitFor(() =>
    expect(screen.queryByText(/Playback was interrupted/)).not.toBeInTheDocument(),
  );
  expect(retry).toHaveBeenCalledOnce();
});

it('offers a manual retry only after preparation fails', async () => {
  const retry = vi.fn(async () => {});
  const props = { title: 'Film', api: fakeMoviePlaybackApi(), onClose: vi.fn(), onRetry: retry };
  const snapshot = {
    requested: true,
    session: null,
    readiness: { state: 'source_unavailable' as const, fillRatio: 0, retryAtMs: 1000 },
  };
  const view = render(<RetrievedPlayerDialog {...props} snapshot={snapshot} />);
  expect(screen.getByText(/Trying again shortly/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
  view.rerender(
    <RetrievedPlayerDialog
      {...props}
      snapshot={{ ...snapshot, readiness: { state: 'failed', fillRatio: 0, retryAtMs: null } }}
    />,
  );
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled());
  expect(retry).toHaveBeenCalledOnce();
  expect(view.container.querySelector('video')).toBeNull();
});

it.each([
  ['is off until the next server start (#579)', true, 'Film retrieval is unavailable for now.', 0],
  ['only waits for the engine', false, /Trying again shortly/, 1],
] as const)(
  'tells an unavailable film apart when retrieval %s',
  (_case, retrievalOff, text, bars) => {
    render(
      <RetrievedPlayerDialog
        title="Film"
        api={fakeMoviePlaybackApi()}
        onClose={vi.fn()}
        onRetry={vi.fn(async () => {})}
        snapshot={{
          requested: true,
          session: null,
          retrievalOff,
          readiness: { state: 'unavailable', fillRatio: 0, retryAtMs: null },
        }}
      />,
    );
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.queryAllByRole('progressbar')).toHaveLength(bars);
  },
);

function moveTo(video: HTMLElement, toSec: number, seeking = false): void {
  const element = video as HTMLVideoElement;
  Object.defineProperty(element, 'seeking', { configurable: true, value: seeking });
  element.currentTime = toSec;
  fireEvent.timeUpdate(element);
}

it('goes back to the last picture when the viewer jumps past the part received (#645)', () => {
  vi.useFakeTimers();
  const { video, attach } = renderSession();
  moveTo(video, 12);

  // A move also sends `timeupdate`: the refused place must not become the last picture.
  moveTo(video, 80, true);
  act(() => attach.mock.calls[0]?.[2].onJump(80));

  expect((video as HTMLVideoElement).currentTime).toBe(12);
  expect(screen.getByText('This part has not arrived yet.')).toBeInTheDocument();
  expect(attach).toHaveBeenCalledOnce();
  act(() => vi.advanceTimersByTime(5_000));
  expect(screen.queryByText('This part has not arrived yet.')).not.toBeInTheDocument();
});

it('explains a second refused jump for its own five seconds', () => {
  vi.useFakeTimers();
  const { attach } = renderSession();
  act(() => attach.mock.calls[0]?.[2].onJump(80));
  act(() => vi.advanceTimersByTime(4_000));
  act(() => attach.mock.calls[0]?.[2].onJump(90));

  act(() => vi.advanceTimersByTime(4_000));

  expect(screen.getByText('This part has not arrived yet.')).toBeInTheDocument();
});

it('keeps the interruption message when a jump is refused afterwards', () => {
  const { video, attach } = renderSession();
  fireEvent.error(video);

  act(() => attach.mock.calls[0]?.[2].onJump(80));

  expect(screen.getByText(/Playback was interrupted/)).toBeInTheDocument();
  expect(screen.queryByText('This part has not arrived yet.')).not.toBeInTheDocument();
});

it('does not refuse its own return to the last picture', () => {
  const { video, attach } = renderSession();
  moveTo(video, 18.01);
  const moves = vi.spyOn(video as HTMLVideoElement, 'currentTime', 'set');

  act(() => attach.mock.calls[0]?.[2].onJump(18.01));

  expect(moves).not.toHaveBeenCalled();
  expect(screen.queryByText('This part has not arrived yet.')).not.toBeInTheDocument();
});

it('drops the refusal at the next move of the viewer, not at its own return', () => {
  const { video, attach } = renderSession();
  moveTo(video, 12);
  act(() => attach.mock.calls[0]?.[2].onJump(80));

  fireEvent.seeking(video);
  expect(screen.getByText('This part has not arrived yet.')).toBeInTheDocument();

  (video as HTMLVideoElement).currentTime = 5;
  fireEvent.seeking(video);
  expect(screen.queryByText('This part has not arrived yet.')).not.toBeInTheDocument();
});

const MAY_PAUSE = 'Playback may pause while more video arrives.';

it('hides the may-pause notice after five seconds of steady playback (#649)', () => {
  vi.useFakeTimers();
  const { video } = renderSession();
  fireEvent.playing(video);
  act(() => vi.advanceTimersByTime(4_999));
  expect(screen.getByText(MAY_PAUSE)).toBeInTheDocument();

  act(() => vi.advanceTimersByTime(1));

  expect(screen.queryByText(MAY_PAUSE)).not.toBeInTheDocument();
});

it.each(['waiting', 'pause'] as const)('does not count a %s as steady playback', (event) => {
  vi.useFakeTimers();
  const { video } = renderSession();
  fireEvent.playing(video);
  act(() => vi.advanceTimersByTime(4_000));
  fireEvent[event](video);
  act(() => vi.advanceTimersByTime(4_000));
  fireEvent.playing(video);

  act(() => vi.advanceTimersByTime(4_000));

  expect(screen.getByText(MAY_PAUSE)).toBeInTheDocument();
});

it('hides the notice at once when the whole film has arrived', () => {
  const { attach } = renderSession();
  expect(screen.getByText(MAY_PAUSE)).toBeInTheDocument();

  act(() => attach.mock.calls[0]?.[2].onComplete?.());

  expect(screen.queryByText(MAY_PAUSE)).not.toBeInTheDocument();
});

it('shows only a real wait once the notice is gone, and drops it on resume', () => {
  const { video, attach } = renderSession();
  act(() => attach.mock.calls[0]?.[2].onComplete?.());

  fireEvent.waiting(video);
  expect(screen.getByText('Waiting for more video…')).toBeInTheDocument();
  fireEvent.playing(video);

  expect(screen.queryByText('Waiting for more video…')).not.toBeInTheDocument();
  expect(screen.queryByText(MAY_PAUSE)).not.toBeInTheDocument();
});
