import { StrictMode } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { PlaybackStart } from '@popcorntv/shared';
import { media } from '../test-fixtures.js';
import { PlayerDialog } from './PlayerDialog.js';
import type { PlaybackApi } from './PlayerDialog.js';
import type { attachHls, HlsSource } from './hls-source.js';

const HLS: Extract<PlaybackStart, { mode: 'hls' }> = {
  mode: 'hls',
  sessionId: 's1',
  url: '/api/playback/sessions/s1/index.m3u8',
  startSec: 0,
  offsetSec: 0,
};
const DIRECT: PlaybackStart = {
  mode: 'direct',
  url: '/api/media/heat/file',
  mime: 'video/mp4',
  startSec: 0,
  offsetSec: 0,
};
const heat = media({ id: 'heat', title: 'Heat', durationSec: 6000 });

type Attach = typeof attachHls;
const SOURCE: HlsSource = { hold: () => undefined, detach: () => undefined };

function fakeApi(result: Awaited<ReturnType<PlaybackApi['start']>>) {
  return {
    start: vi.fn<PlaybackApi['start']>(async () => result),
    heartbeat: vi.fn(async () => undefined),
    stop: vi.fn(async () => undefined),
    save: vi.fn<PlaybackApi['save']>(async () => undefined),
  };
}

afterEach(() => {
  vi.useRealTimers();
});

describe('PlayerDialog over HLS', () => {
  it('attaches the playlist, then detaches and ends the session on close', async () => {
    const api = fakeApi(HLS);
    const detach = vi.fn();
    const attach = vi.fn<Attach>(async () => ({ ...SOURCE, detach }));
    const user = userEvent.setup();
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        onClose={vi.fn()}
        api={api}
        attach={attach}
      />,
    );

    await waitFor(() => expect(attach).toHaveBeenCalledOnce());
    const [video, stream] = attach.mock.calls[0] as Parameters<Attach>;
    expect(video.tagName).toBe('VIDEO');
    expect(video.hasAttribute('src')).toBe(false);
    expect(stream).toMatchObject({ url: HLS.url, startSec: 0, offsetSec: 0, durationSec: 6000 });

    await user.click(screen.getByRole('button', { name: 'Close player' }));
    await waitFor(() => expect(api.stop).toHaveBeenCalledWith('s1'));
  });

  it('ends the session and hands its last save to onClose on browser Back (#169)', async () => {
    const api = fakeApi(HLS);
    const onClose = vi.fn();
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        onClose={onClose}
        api={api}
        attach={async () => SOURCE}
      />,
    );
    await waitFor(() => expect(api.start).toHaveBeenCalledOnce());

    history.back();

    await waitFor(() => expect(api.stop).toHaveBeenCalledWith('s1'));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('detaches hls.js when it unmounts, leaving the session to close or the watchdog', async () => {
    const api = fakeApi(HLS);
    const detach = vi.fn();
    const { unmount } = render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        onClose={vi.fn()}
        api={api}
        attach={async () => ({ ...SOURCE, detach })}
      />,
    );
    await waitFor(() => expect(document.querySelector('video')).not.toBeNull());
    await act(async () => undefined);

    unmount();

    expect(detach).toHaveBeenCalledOnce();
    expect(api.stop).not.toHaveBeenCalled();
  });

  it('starts one session only, even when effects run twice (StrictMode)', async () => {
    const api = fakeApi(HLS);
    render(
      <StrictMode>
        <PlayerDialog
          profileId="kid"
          item={heat}
          directPlay={false}
          onClose={vi.fn()}
          api={api}
          attach={async () => SOURCE}
        />
      </StrictMode>,
    );
    await waitFor(() => expect(document.querySelector('video')).not.toBeNull());

    expect(api.start).toHaveBeenCalledOnce();
    expect(api.stop).not.toHaveBeenCalled();
  });

  it('sends a heartbeat every 20 s while open', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    const api = fakeApi(HLS);
    const attach = vi.fn(async () => SOURCE);
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        onClose={vi.fn()}
        api={api}
        attach={attach}
      />,
    );
    await waitFor(() => expect(document.querySelector('video')).not.toBeNull());
    // The interval starts in the effect that also calls `attach`: the video can show before
    // that effect ran (fake `setInterval` also stalls waitFor's polling), so flush it here.
    await act(async () => undefined);
    expect(attach).toHaveBeenCalled();

    vi.advanceTimersByTime(40_000);

    expect(api.heartbeat).toHaveBeenCalledTimes(2);
    expect(api.heartbeat).toHaveBeenCalledWith('s1');
  });

  it('stops the heartbeat once unmounted', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    const api = fakeApi(HLS);
    const { unmount } = render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        onClose={vi.fn()}
        api={api}
        attach={async () => SOURCE}
      />,
    );
    await waitFor(() => expect(document.querySelector('video')).not.toBeNull());

    unmount();
    vi.advanceTimersByTime(60_000);

    expect(api.heartbeat).not.toHaveBeenCalled();
  });

  it('shows the failure message when hls.js reports a fatal error', async () => {
    const api = fakeApi(HLS);
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        onClose={vi.fn()}
        api={api}
        attach={async (_video, _stream, { onFatal }) => {
          onFatal();
          return SOURCE;
        }}
      />,
    );

    expect(await screen.findByRole('alert')).toHaveTextContent('This file could not be played.');
    await waitFor(() => expect(api.stop).toHaveBeenCalledWith('s1'));
  });

  it('fails when the hls.js chunk cannot be loaded', async () => {
    const api = fakeApi(HLS);
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        onClose={vi.fn()}
        api={api}
        attach={async () => {
          throw new TypeError('Failed to fetch dynamically imported module');
        }}
      />,
    );

    expect(await screen.findByRole('alert')).toHaveTextContent('This file could not be played.');
  });

  it('tells the viewer when another title holds the transcoder', async () => {
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        onClose={vi.fn()}
        api={fakeApi('busy')}
      />,
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Another title is being transcoded. Try again later.',
    );
  });

  it('shows a status while the server prepares the stream', () => {
    const api = { ...fakeApi(HLS), start: vi.fn(() => new Promise<never>(() => undefined)) };
    render(
      <PlayerDialog profileId="kid" item={heat} directPlay={false} onClose={vi.fn()} api={api} />,
    );

    expect(screen.getByRole('status')).toHaveTextContent('Preparing playback…');
  });

  it('shows the failure message when the server cannot start', async () => {
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        onClose={vi.fn()}
        api={fakeApi('failed')}
      />,
    );

    expect(await screen.findByRole('alert')).toHaveTextContent('This file could not be played.');
  });

  it('ends a session that was still starting when the player closed', async () => {
    let resolve: (start: PlaybackStart) => void = () => undefined;
    const api = {
      ...fakeApi(HLS),
      start: vi.fn(() => new Promise<PlaybackStart>((done) => (resolve = done))),
    };
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(
      <PlayerDialog profileId="kid" item={heat} directPlay={false} onClose={onClose} api={api} />,
    );

    await user.click(screen.getByRole('button', { name: 'Close player' }));
    await act(async () => resolve(HLS));

    expect(onClose).toHaveBeenCalledOnce();
    expect(api.stop).toHaveBeenCalledWith('s1');
  });

  it('has no session to end for direct play', async () => {
    const api = fakeApi(DIRECT);
    const user = userEvent.setup();
    render(<PlayerDialog profileId="kid" item={heat} directPlay onClose={vi.fn()} api={api} />);
    await waitFor(() => expect(document.querySelector('video')).not.toBeNull());

    await user.click(screen.getByRole('button', { name: 'Close player' }));

    expect(api.stop).not.toHaveBeenCalled();
  });
});

async function videoOf(): Promise<HTMLVideoElement> {
  await waitFor(() => expect(document.querySelector('video')).not.toBeNull());
  return document.querySelector('video') as HTMLVideoElement;
}

describe('PlayerDialog resume and progress', () => {
  it('asks for the resume offset and seeks a direct-played file to it', async () => {
    const api = fakeApi({ ...DIRECT, startSec: 754 });
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay
        startSec={754}
        onClose={vi.fn()}
        api={api}
      />,
    );
    const element = await videoOf();

    fireEvent.loadedMetadata(element);

    expect(api.start).toHaveBeenCalledWith({
      mediaId: 'heat',
      directPlay: true,
      startSec: 754,
      audioIndex: 0,
    });
    expect(element.currentTime).toBe(754);
  });

  it("leaves the start of a resumed HLS film to its source, then saves the film's time", async () => {
    const api = fakeApi({ ...HLS, startSec: 754, offsetSec: 754 });
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        startSec={754}
        onClose={vi.fn()}
        api={api}
        attach={async () => SOURCE}
      />,
    );
    const element = await videoOf();

    fireEvent.loadedMetadata(element);
    // hls.js goes there itself: a seek of ours would stop it from skipping an empty start.
    expect(element.currentTime).toBe(0);
    fireEvent.pause(element);
    expect(api.save).not.toHaveBeenCalled();
    element.currentTime = 766.7;
    fireEvent.seeked(element);
    fireEvent.pause(element);

    await waitFor(() => expect(api.save).toHaveBeenCalledWith('kid', 'heat', 766));
  });

  it('saves whole seconds of a copied HLS film', async () => {
    const api = fakeApi({ ...HLS, startSec: 42, offsetSec: 39.96 });
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay={false}
        startSec={42}
        onClose={vi.fn()}
        api={api}
        attach={async () => SOURCE}
      />,
    );
    const element = await videoOf();

    fireEvent.loadedMetadata(element);
    element.currentTime = 40.01;
    fireEvent.seeked(element);
    fireEvent.pause(element);

    await waitFor(() => expect(api.save).toHaveBeenCalledWith('kid', 'heat', 40));
  });

  it('honours the server starting over instead of the asked offset', async () => {
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay
        startSec={754}
        onClose={vi.fn()}
        api={fakeApi(DIRECT)}
      />,
    );
    const element = await videoOf();

    fireEvent.loadedMetadata(element);

    expect(element.currentTime).toBe(0);
  });

  it('runs saves one after another so an older one never lands last', async () => {
    const api = fakeApi(DIRECT);
    let release: () => void = () => undefined;
    const order: number[] = [];
    api.save
      .mockImplementationOnce(async (_profile: string, _id: string, at: number) => {
        await new Promise<void>((done) => (release = done));
        order.push(at);
      })
      .mockImplementation(async (_profile: string, _id: string, at: number) => {
        order.push(at);
      });
    render(<PlayerDialog profileId="kid" item={heat} directPlay onClose={vi.fn()} api={api} />);
    const element = await videoOf();
    fireEvent.loadedMetadata(element);

    element.currentTime = 10;
    fireEvent.pause(element);
    element.currentTime = 20;
    fireEvent.pause(element);
    await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
    await act(async () => release());

    await waitFor(() => expect(order).toEqual([10, 20]));
  });

  it('saves the position when the player closes', async () => {
    const api = fakeApi(DIRECT);
    const user = userEvent.setup();
    render(<PlayerDialog profileId="kid" item={heat} directPlay onClose={vi.fn()} api={api} />);
    const element = await videoOf();
    fireEvent.loadedMetadata(element);
    element.currentTime = 30;

    await user.click(screen.getByRole('button', { name: 'Close player' }));

    expect(api.save).toHaveBeenCalledWith('kid', 'heat', 30);
  });

  it('saves every 10 s while playing, not while paused', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = fakeApi(DIRECT);
    render(<PlayerDialog profileId="kid" item={heat} directPlay onClose={vi.fn()} api={api} />);
    const element = await videoOf();
    let paused = true;
    Object.defineProperty(element, 'paused', { get: () => paused });
    fireEvent.loadedMetadata(element);
    element.currentTime = 5;

    await act(async () => vi.advanceTimersByTime(10_000));
    expect(api.save).not.toHaveBeenCalled();
    paused = false;
    await act(async () => vi.advanceTimersByTime(10_000));

    expect(api.save).toHaveBeenCalledOnce();
    expect(api.save).toHaveBeenCalledWith('kid', 'heat', 5);
  });

  it('saves nothing before the picture at the resume point', async () => {
    const api = fakeApi({ ...DIRECT, startSec: 754 });
    const user = userEvent.setup();
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay
        startSec={754}
        onClose={vi.fn()}
        api={api}
      />,
    );
    const element = await videoOf();

    fireEvent.pause(element);
    fireEvent.loadedMetadata(element);
    fireEvent.pause(element);
    await user.click(screen.getByRole('button', { name: 'Close player' }));

    expect(api.save).not.toHaveBeenCalled();
  });
});

describe('PlayerDialog next episode', () => {
  const episode = media({ id: 'e1', title: 'Pilot', kind: 'episode', durationSec: 100 });
  const following = media({ id: 'e2', title: 'Second', kind: 'episode', durationSec: 100 });

  it('offers the next episode at 90 %, then ends this session and plays it', async () => {
    const api = fakeApi(HLS);
    const onNext = vi.fn();
    const user = userEvent.setup();
    render(
      <PlayerDialog
        profileId="kid"
        item={episode}
        directPlay={false}
        next={following}
        onNext={onNext}
        onClose={vi.fn()}
        api={api}
        attach={async () => SOURCE}
      />,
    );
    const element = await videoOf();
    fireEvent.loadedMetadata(element);
    element.currentTime = 89;
    fireEvent.timeUpdate(element);
    expect(screen.queryByRole('button', { name: /Next episode/ })).toBeNull();

    element.currentTime = 90;
    fireEvent.timeUpdate(element);
    await user.click(screen.getByRole('button', { name: 'Next episode: Second ▶' }));

    expect(api.save).toHaveBeenCalledWith('kid', 'e1', 90);
    expect(api.stop).toHaveBeenCalledWith('s1');
    expect(onNext).toHaveBeenCalledWith(following);
  });

  it('offers it when the video ends, even without a known duration', async () => {
    render(
      <PlayerDialog
        profileId="kid"
        item={{ ...episode, durationSec: null }}
        directPlay
        next={following}
        onClose={vi.fn()}
        api={fakeApi(DIRECT)}
      />,
    );
    const element = await videoOf();

    fireEvent.ended(element);

    expect(screen.getByRole('button', { name: 'Next episode: Second ▶' })).toBeInTheDocument();
  });

  it.each([
    { state: 'leaves full screen at the end', next: following, leaves: 1 },
    { state: 'stays in full screen after the last episode', next: null, leaves: 0 },
  ])('$state, where the button would be hidden (#648)', async ({ next, leaves }) => {
    const exit = vi.fn(async () => undefined);
    render(
      <PlayerDialog
        profileId="kid"
        item={episode}
        directPlay
        next={next}
        onClose={vi.fn()}
        api={fakeApi(DIRECT)}
      />,
    );
    const element = await videoOf();
    // jsdom has no full screen: both members are own properties, removed below.
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, value: element });
    Object.defineProperty(document, 'exitFullscreen', { configurable: true, value: exit });
    try {
      fireEvent.ended(element);

      expect(exit).toHaveBeenCalledTimes(leaves);
    } finally {
      Reflect.deleteProperty(document, 'fullscreenElement');
      Reflect.deleteProperty(document, 'exitFullscreen');
    }
  });

  it('does not trust a growing HLS duration when the file duration is unknown', async () => {
    render(
      <PlayerDialog
        profileId="kid"
        item={{ ...episode, durationSec: null }}
        directPlay={false}
        next={following}
        onClose={vi.fn()}
        api={fakeApi(HLS)}
        attach={async () => SOURCE}
      />,
    );
    const element = await videoOf();
    Object.defineProperty(element, 'duration', { value: 12 });
    fireEvent.loadedMetadata(element);
    element.currentTime = 11;

    fireEvent.timeUpdate(element);

    expect(screen.queryByRole('button', { name: /Next episode/ })).toBeNull();
  });

  it('uses the element duration in direct play when the file duration is unknown', async () => {
    render(
      <PlayerDialog
        profileId="kid"
        item={{ ...episode, durationSec: null }}
        directPlay
        next={following}
        onClose={vi.fn()}
        api={fakeApi(DIRECT)}
      />,
    );
    const element = await videoOf();
    Object.defineProperty(element, 'duration', { value: 100 });
    fireEvent.loadedMetadata(element);
    element.currentTime = 90;

    fireEvent.timeUpdate(element);

    expect(screen.getByRole('button', { name: 'Next episode: Second ▶' })).toBeInTheDocument();
  });

  it('offers nothing after the last episode', async () => {
    render(
      <PlayerDialog
        profileId="kid"
        item={episode}
        directPlay
        onClose={vi.fn()}
        api={fakeApi(DIRECT)}
      />,
    );
    const element = await videoOf();
    fireEvent.loadedMetadata(element);
    element.currentTime = 99;

    fireEvent.timeUpdate(element);
    fireEvent.ended(element);

    expect(screen.queryByRole('button', { name: /Next episode/ })).toBeNull();
  });
});

describe('PlayerDialog subtitles', () => {
  const subtitled = media({
    id: 'heat',
    title: 'Heat',
    streams: [
      { type: 'video', codec: 'h264', width: 1920, height: 1080, language: null },
      { type: 'subtitle', codec: 'hdmv_pgs_subtitle', width: null, height: null, language: 'eng' },
      { type: 'subtitle', codec: 'subrip', width: null, height: null, language: 'fre' },
      { type: 'subtitle', codec: 'ass', width: null, height: null, language: null },
    ],
  });

  it('adds one unshifted track per text subtitle stream, also in a resumed HLS film', async () => {
    const api = fakeApi({ ...HLS, startSec: 754, offsetSec: 754 });
    render(
      <PlayerDialog
        profileId="kid"
        item={subtitled}
        directPlay={false}
        startSec={754}
        onClose={vi.fn()}
        api={api}
        attach={async () => SOURCE}
      />,
    );

    const tracks = [...(await videoOf()).querySelectorAll('track')];

    expect(
      tracks.map((track) => [track.kind, track.label, track.srclang, track.getAttribute('src')]),
    ).toEqual([
      ['subtitles', 'Français', 'fre', '/api/media/heat/subtitles/1?offsetSec=0'],
      ['subtitles', 'Track 3', '', '/api/media/heat/subtitles/2?offsetSec=0'],
    ]);
  });

  it('asks for unshifted tracks in direct play', async () => {
    render(
      <PlayerDialog
        profileId="kid"
        item={subtitled}
        directPlay
        onClose={vi.fn()}
        api={fakeApi(DIRECT)}
      />,
    );

    const track = (await videoOf()).querySelector('track');

    expect(track?.getAttribute('src')).toBe('/api/media/heat/subtitles/1?offsetSec=0');
  });

  it('adds no track when the file has no text subtitles', async () => {
    render(
      <PlayerDialog
        profileId="kid"
        item={heat}
        directPlay
        onClose={vi.fn()}
        api={fakeApi(DIRECT)}
      />,
    );

    expect((await videoOf()).querySelectorAll('track')).toHaveLength(0);
  });
});

describe('PlayerDialog jump outside the converted part (#645)', () => {
  const episode = media({ id: 'e1', title: 'Pilot', kind: 'episode', durationSec: 100 });
  const following = media({ id: 'e2', title: 'Second', kind: 'episode', durationSec: 100 });

  function session(id: string, startSec: number): PlaybackStart {
    return { ...HLS, sessionId: id, url: `/api/playback/sessions/${id}/index.m3u8`, startSec };
  }

  /** A playing film of 100 s resumed at 30 s; `jump` is what hls-source reports. */
  async function playingFilm(paused = false) {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = fakeApi(session('s1', 30));
    api.start
      .mockResolvedValueOnce(session('s1', 30))
      .mockImplementation(async ({ startSec = 0 }) => session('s2', startSec));
    const hold = vi.fn();
    const attach = vi.fn<Attach>(async () => ({ ...SOURCE, hold }));
    const onNext = vi.fn();
    const onClose = vi.fn();
    render(
      <PlayerDialog
        profileId="kid"
        item={episode}
        directPlay={false}
        startSec={30}
        audioIndex={1}
        next={following}
        onNext={onNext}
        onClose={onClose}
        api={api}
        attach={attach}
      />,
    );
    const element = await videoOf();
    await waitFor(() => expect(attach).toHaveBeenCalledOnce());
    const state = { paused };
    Object.defineProperty(element, 'paused', { get: () => state.paused });
    element.pause = vi.fn(() => {
      state.paused = true;
    });
    fireEvent.loadedMetadata(element);
    fireEvent.seeked(element);
    const jump = (toSec: number): void => {
      element.currentTime = toSec;
      act(() => attach.mock.lastCall?.[2].onJump(toSec));
    };
    const wait = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
    return { api, attach, element, hold, jump, onClose, onNext, wait };
  }

  it('ends the session, opens one at the place asked and plays on in the same video', async () => {
    const { api, attach, element, hold, jump, wait } = await playingFilm();
    api.start.mockResolvedValue(session('s2', 80));

    jump(80.6);

    expect(screen.getByRole('status')).toHaveTextContent('Preparing playback…');
    expect(hold).toHaveBeenCalledOnce();
    expect(element.paused).toBe(true);
    expect(api.stop).not.toHaveBeenCalled();
    await wait(300);
    expect(api.stop).toHaveBeenCalledExactlyOnceWith('s1');
    expect(api.start).toHaveBeenLastCalledWith({
      mediaId: 'e1',
      directPlay: false,
      startSec: 80,
      audioIndex: 1,
    });
    expect(attach).toHaveBeenCalledTimes(2);
    expect(attach.mock.lastCall?.[1]).toMatchObject({ startSec: 80, durationSec: 100 });
    expect(document.querySelector('video')).toBe(element);
    expect(element.autoplay).toBe(true);
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('keeps a paused film paused', async () => {
    const { api, element, jump, wait } = await playingFilm(true);
    api.start.mockResolvedValue(session('s2', 80));

    jump(80);
    await wait(300);

    expect(element.autoplay).toBe(false);
  });

  it('plays on when the browser pauses for a drag and plays at its end (Chromium)', async () => {
    const { api, element, jump, wait } = await playingFilm(true);
    api.start.mockResolvedValue(session('s2', 80));

    jump(80);
    fireEvent.play(element);
    await wait(300);

    expect(element.pause).toHaveBeenCalledTimes(2);
    expect(element.autoplay).toBe(true);
  });

  it('opens one session for the last of several quick moves', async () => {
    const { api, jump, wait } = await playingFilm();

    jump(80);
    await wait(200);
    jump(10);
    await wait(200);
    jump(60);
    await wait(300);

    expect(api.start.mock.calls.map(([body]) => body.startSec)).toEqual([30, 60]);
  });

  it('closes a session outdated while it was starting, then opens the last place asked', async () => {
    const { api, attach, jump, wait } = await playingFilm();
    let ready: (start: PlaybackStart) => void = () => undefined;
    api.start.mockReturnValueOnce(new Promise((done) => (ready = done)));
    api.start.mockResolvedValue(session('s3', 10));

    jump(80);
    await wait(300);
    jump(10);
    await wait(300);
    await act(async () => ready(session('s2', 80)));
    await wait(0);

    expect(api.stop.mock.calls).toEqual([['s1'], ['s2']]);
    expect(attach).toHaveBeenCalledTimes(2);
    expect(attach.mock.lastCall?.[1].startSec).toBe(10);
  });

  it.each([
    ['at the very end', 99.8, 99],
    ['before the start', -1, 0],
  ])('asks for a place the server accepts %s', async (_case, toSec, startSec) => {
    const { api, jump, wait } = await playingFilm();

    jump(toSec);
    await wait(300);

    expect(api.start.mock.lastCall?.[0].startSec).toBe(startSec);
  });

  it('tries again while the slot of the closed session is still held', async () => {
    const { api, attach, jump, wait } = await playingFilm();
    api.start.mockResolvedValueOnce('busy').mockResolvedValueOnce('busy');

    jump(80);
    await wait(1_300);
    expect(screen.getByRole('status')).toBeInTheDocument();
    await wait(1_000);

    expect(api.start).toHaveBeenCalledTimes(4);
    expect(attach).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('stops trying when the player closes while the slot is still held', async () => {
    const { api, jump, wait } = await playingFilm();
    api.start.mockResolvedValue('busy');

    jump(80);
    await wait(300);
    fireEvent.click(screen.getByRole('button', { name: 'Close player' }));
    await wait(5_000);

    expect(api.start).toHaveBeenCalledTimes(2);
    expect(api.stop).toHaveBeenCalledExactlyOnceWith('s1');
  });

  it('gives up after ten more tries, without losing the saved position', async () => {
    const { api, jump, wait } = await playingFilm();
    api.start.mockResolvedValue('busy');

    jump(80);
    await wait(10_300);

    expect(screen.getByRole('alert')).toHaveTextContent('Another title is being transcoded.');
    expect(api.start).toHaveBeenCalledTimes(12);
    fireEvent.click(screen.getByRole('button', { name: 'Close player' }));
    expect(api.save).not.toHaveBeenCalled();
  });

  it('shows the failure when the new session cannot start', async () => {
    const { api, jump, wait } = await playingFilm();
    api.start.mockResolvedValue('failed');

    jump(80);
    await wait(300);

    expect(screen.getByRole('alert')).toHaveTextContent('This file could not be played.');
  });

  it('ignores an error of the stream being replaced, not of the new one', async () => {
    const { attach, jump, wait } = await playingFilm();

    jump(80);
    act(() => attach.mock.calls[0]?.[2].onFatal());
    await wait(300);
    act(() => attach.mock.calls[0]?.[2].onFatal());
    expect(screen.queryByRole('alert')).toBeNull();

    act(() => attach.mock.calls[1]?.[2].onFatal());
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('saves nothing from the move until the new picture', async () => {
    const { api, element, jump, wait } = await playingFilm();
    api.start.mockResolvedValue(session('s2', 80));

    jump(80);
    fireEvent.seeked(element);
    fireEvent.pause(element);
    await wait(300);
    fireEvent.loadedMetadata(element);
    fireEvent.pause(element);
    expect(api.save).not.toHaveBeenCalled();

    fireEvent.seeked(element);
    fireEvent.pause(element);
    await waitFor(() => expect(api.save).toHaveBeenCalledWith('kid', 'e1', 80));
  });

  it('does not save the place asked when the browser pauses before it announces the move', async () => {
    const { api, element, jump, wait } = await playingFilm();
    api.start.mockResolvedValue('failed');
    const seeking = vi.spyOn(element, 'seeking', 'get').mockReturnValue(true);

    element.currentTime = 95;
    fireEvent.pause(element);
    fireEvent.timeUpdate(element);
    jump(95);
    seeking.mockReturnValue(false);
    await wait(300);
    fireEvent.click(screen.getByRole('button', { name: 'Close player' }));

    expect(api.save).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /Next episode/ })).toBeNull();
  });

  it('plays on when Play is pressed after the new session, before its picture', async () => {
    const { element, jump, wait } = await playingFilm(true);

    jump(80);
    await wait(300);
    fireEvent.play(element);
    jump(10);
    await wait(300);

    expect(element.autoplay).toBe(true);
  });

  it('keeps playing when the viewer moves again before the new picture', async () => {
    const { api, element, jump, wait } = await playingFilm();
    api.start.mockResolvedValueOnce(session('s2', 80)).mockResolvedValueOnce(session('s3', 10));

    jump(80);
    await wait(300);
    jump(10);
    await wait(300);

    expect(element.autoplay).toBe(true);
    expect(api.stop.mock.calls).toEqual([['s1'], ['s2']]);
  });

  it('opens nothing when the player closes just after the move', async () => {
    const { api, jump, onClose, wait } = await playingFilm();

    jump(80);
    fireEvent.click(screen.getByRole('button', { name: 'Close player' }));
    await wait(1_000);

    expect(onClose).toHaveBeenCalledOnce();
    expect(api.start).toHaveBeenCalledOnce();
    expect(api.stop).toHaveBeenCalledExactlyOnceWith('s1');
    expect(api.save).not.toHaveBeenCalled();
  });

  it('ends the new session when the player closes while it starts', async () => {
    const { api, jump, wait } = await playingFilm();
    let ready: (start: PlaybackStart) => void = () => undefined;
    api.start.mockReturnValueOnce(new Promise((done) => (ready = done)));

    jump(80);
    await wait(300);
    fireEvent.click(screen.getByRole('button', { name: 'Close player' }));
    await act(async () => ready(session('s2', 80)));
    await wait(0);

    expect(api.stop.mock.calls).toEqual([['s1'], ['s2']]);
  });

  it('plays the next episode asked during a jump, and opens nothing more', async () => {
    const { api, element, jump, onNext, wait } = await playingFilm();
    fireEvent.ended(element);

    jump(10);
    fireEvent.click(screen.getByRole('button', { name: /Next episode/ }));
    await wait(1_000);

    expect(onNext).toHaveBeenCalledExactlyOnceWith(following);
    expect(api.start).toHaveBeenCalledOnce();
    expect(api.stop).toHaveBeenCalledExactlyOnceWith('s1');
  });
});
