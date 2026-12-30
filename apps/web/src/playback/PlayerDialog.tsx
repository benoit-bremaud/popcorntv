import { useEffect, useRef, useState } from 'react';
import { isFinished, subtitleTracks } from '@popcorntv/shared';
import type { Media, PlaybackStart } from '@popcorntv/shared';
import { saveProgress, sendHeartbeat, startPlayback, stopPlayback, subtitleUrl } from '../api.js';
import { attachHls } from './hls-source.js';
import type { HlsSource } from './hls-source.js';
import { languageLabel } from './language.js';
import { useHistoryLayer } from '../history-layer.js';

/** The server calls the player needs; injected by tests. */
export interface PlaybackApi {
  readonly start: typeof startPlayback;
  readonly heartbeat: typeof sendHeartbeat;
  readonly stop: typeof stopPlayback;
  readonly save: typeof saveProgress;
}

const DEFAULT_API: PlaybackApi = {
  start: startPlayback,
  heartbeat: sendHeartbeat,
  stop: stopPlayback,
  save: saveProgress,
};

/** A paused player must keep its session under the 60 s idle limit (ADR-0006 §4). */
const HEARTBEAT_MS = 20_000;
/** At most 10 s of viewing lost if the tab dies (ADR-0007 §3). */
const SAVE_MS = 10_000;

/** Dragging the bar moves many times: only the last place asked opens a session. */
const SETTLE_MS = 300;
const BUSY_RETRY_MS = 1_000;
const BUSY_RETRIES = 10;

const FAILED = 'This file could not be played.';
const BUSY = 'Another title is being transcoded. Try again later.';

type Status =
  | { readonly kind: 'starting' }
  | {
      readonly kind: 'ready';
      readonly start: PlaybackStart;
      /** False when the film was paused before a jump: it stays so. */
      readonly playing: boolean;
      readonly jumping: boolean;
    }
  | { readonly kind: 'error'; readonly message: string };

type Props = {
  readonly item: Media;
  /** The active profile, whose position is saved (ADR-0008 §1). */
  readonly profileId: string;
  /** The browser's own direct-play answer; the server confirms it (spec hls-transcode). */
  readonly directPlay: boolean;
  /** Media time to resume at (UC6); 0 starts over. */
  readonly startSec?: number;
  /** Audio track among the file's audio streams (spec audio-track R2); 0 is the default. */
  readonly audioIndex?: number;
  /** The episode after this one (UC7), offered once this one is finished or ended. */
  readonly next?: Media | null;
  /** Plays `next`; this player's session is already ended and its position saved. */
  readonly onNext?: (next: Media) => void;
  /** `saved` settles once the last position is stored (or its save failed). */
  readonly onClose: (saved: Promise<void>) => void;
  readonly api?: PlaybackApi;
  readonly attach?: typeof attachHls;
};

/**
 * UC5 / UC6 / UC7: a full-viewport modal `<dialog>` on the native `<video controls>`. It asks the
 * server for a playback session, then plays the file directly or the HLS playlist, sends
 * heartbeats while open, and ends the session on `close` (Close, Escape or Back); a tab closed
 * without it is left to the server's idle watchdog. It resumes at `startSec`, saves the
 * position every 10 s while playing, on pause and on close, and offers the next episode. A jump
 * outside the converted part opens a new session there (ADR-0055).
 */
export function PlayerDialog({
  item,
  profileId,
  directPlay,
  startSec = 0,
  audioIndex = 0,
  next = null,
  onNext,
  onClose,
  api = DEFAULT_API,
  attach = attachHls,
}: Props): React.JSX.Element {
  const ref = useRef<HTMLDialogElement>(null);
  // Back closes the layer; a close by button or Escape leaves its entry (ADR-0024).
  useHistoryLayer(ref);
  const video = useRef<HTMLVideoElement>(null);
  const [status, setStatus] = useState<Status>({ kind: 'starting' });
  const [offerNext, setOfferNext] = useState(false);
  /** No position is known (nor saved) before the picture at the asked start is ready. */
  const positioned = useRef(false);
  const leaving = useRef(false);
  /** Playback is over: the message shows and the transcode slot is freed (spec 4a). */
  const fail = (): void => {
    // Moving to the next episode ends the session first: hls.js 404s are expected then.
    if (leaving.current) return;
    setStatus({ kind: 'error', message: FAILED });
    void endSession();
  };

  useEffect(() => {
    const dialog = ref.current;
    if (dialog !== null && !dialog.open) dialog.showModal();
  }, []);

  // One start per mounted player: StrictMode re-runs effects, and a second POST would race
  // the first for the transcode slot. The session ends on `close`, not in a cleanup. A jump
  // replaces it, once the session before it has ended.
  const started = useRef<ReturnType<PlaybackApi['start']> | null>(null);

  useEffect(() => {
    started.current ??= api.start({ mediaId: item.id, directPlay, startSec, audioIndex });
    let active = true;
    const run = async (): Promise<void> => {
      const result = await started.current;
      if (active && result !== null) show(result);
    };
    void run();
    return () => {
      active = false;
    };
    // Mount only: a new title remounts the player (`key` in DetailDialog).
  }, []);

  function show(result: Awaited<ReturnType<PlaybackApi['start']>>): void {
    jumping.current = false;
    if (result === 'busy') setStatus({ kind: 'error', message: BUSY });
    else if (result === 'failed') setStatus({ kind: 'error', message: FAILED });
    else {
      setStatus({ kind: 'ready', start: result, playing: playing.current, jumping: false });
    }
  }

  /** Close button, Escape, Back: the HLS session ends (even if it is still starting). */
  async function endSession(): Promise<void> {
    cancelJump();
    await stopStarted();
  }

  async function stopStarted(): Promise<void> {
    const result = await started.current;
    if (result !== null && typeof result === 'object' && result.mode === 'hls') {
      await api.stop(result.sessionId);
    }
  }

  const start = status.kind === 'ready' ? status.start : null;

  // --- Jump outside the converted part (spec hls-transcode 5d to 5f, ADR-0055) ---

  /** The stream on screen; held while a jump is prepared. */
  const source = useRef<HlsSource | null>(null);
  /** From the viewer's move until the new session is attached. */
  const jumping = useRef(false);
  /** Whether the film plays once the session is ready; the player pauses it meanwhile. */
  const playing = useRef(true);
  /** Number of the last request: a jump, a close or the next episode outdates the others. */
  const request = useRef(0);
  const settle = useRef<ReturnType<typeof setTimeout>>(undefined);
  /** Jumps open their session one after another: two never race for the transcode slot. */
  const jumps = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => () => cancelJump(), []);

  function cancelJump(): void {
    request.current += 1;
    clearTimeout(settle.current);
  }

  function jump(toSec: number): void {
    const element = video.current;
    if (element === null || leaving.current) return;
    // Before the first picture the element is paused whatever the viewer wants.
    if (!jumping.current && positioned.current) playing.current = !element.paused;
    jumping.current = true;
    positioned.current = false;
    source.current?.hold();
    element.pause();
    setStatus((current) => (current.kind === 'ready' ? { ...current, jumping: true } : current));
    cancelJump();
    const asked = request.current;
    settle.current = setTimeout(() => {
      jumps.current = jumps.current.then(() => restart(asked, toSec));
    }, SETTLE_MS);
  }

  async function restart(asked: number, toSec: number): Promise<void> {
    if (asked !== request.current) return;
    await stopStarted();
    if (asked !== request.current) return;
    started.current = openAt(asked, toSec);
    const result = await started.current;
    // Outdated: whoever made the later request ends this session.
    if (asked === request.current) show(result);
  }

  async function openAt(asked: number, toSec: number): ReturnType<PlaybackApi['start']> {
    // The server starts over at or past the end.
    const last = item.durationSec === null ? Infinity : item.durationSec - 1;
    const at = Math.max(0, Math.min(Math.floor(toSec), last));
    const body = { mediaId: item.id, directPlay: false, startSec: at, audioIndex };
    return startOnceFree(asked, body, BUSY_RETRIES);
  }

  /** The slot of the session just closed may still be held: `busy` is tried again for a while. */
  async function startOnceFree(
    asked: number,
    body: Parameters<PlaybackApi['start']>[0],
    retries: number,
  ): ReturnType<PlaybackApi['start']> {
    const result = await api.start(body);
    if (result !== 'busy' || retries === 0) return result;
    await new Promise((resolve) => setTimeout(resolve, BUSY_RETRY_MS));
    return asked === request.current ? startOnceFree(asked, body, retries - 1) : result;
  }

  /**
   * The film's time of the picture on screen, whatever the mode (ADR-0055). None during a move: the
   * browser pauses first, with the element already at the place asked, and announces the move after.
   */
  function position(): number | null {
    const element = video.current;
    if (!positioned.current || element === null || element.seeking) return null;
    return Math.floor(element.currentTime);
  }

  /** Saves run one after another, so an older position can never land last. */
  const saves = useRef<Promise<void>>(Promise.resolve());

  function save(): Promise<void> {
    const at = position();
    if (at === null) return saves.current;
    saves.current = saves.current.then(() => api.save(profileId, item.id, at));
    return saves.current;
  }

  function positionKnown(): void {
    if (!jumping.current) positioned.current = true;
  }

  /**
   * The server's effective start: it starts over when the asked one is past the end. Direct play
   * seeks here; an HLS source goes there itself. Either way `seeked` tells when it is shown.
   */
  function seekToStart(): void {
    const element = video.current;
    if (element === null || start === null) return;
    if (start.startSec === 0) positionKnown();
    else if (start.mode === 'direct') element.currentTime = start.startSec;
  }

  /**
   * UC7 trigger: 90 % of the duration or the end. Without the file's duration only a
   * direct-played element knows it: a growing HLS playlist reports what is written so far.
   */
  function checkFinished(): void {
    const at = position();
    const element = video.current;
    if (next === null || offerNext || at === null || element === null) return;
    const elementDuration =
      start?.mode === 'direct' && Number.isFinite(element.duration)
        ? Math.floor(element.duration)
        : null;
    const durationSec = item.durationSec ?? elementDuration;
    if (isFinished({ positionSec: at, durationSec })) setOfferNext(true);
  }

  async function playNext(episode: Media): Promise<void> {
    leaving.current = true;
    await save();
    await endSession();
    onNext?.(episode);
  }

  useEffect(() => {
    if (start === null) return;
    const timer = setInterval(() => {
      if (video.current?.paused === false) void save();
    }, SAVE_MS);
    return () => clearInterval(timer);
    // `save` reads refs and `start` only: the interval is reset when playback (re)starts.
  }, [start]);

  useEffect(() => {
    const element = video.current;
    if (start?.mode !== 'hls' || element === null) return;
    let active = true;
    const run = async (): Promise<void> => {
      let attached: HlsSource;
      const stream = { ...start, durationSec: item.durationSec };
      // The session of a held source is being closed: its errors are expected.
      const onFatal = (): void => {
        if (active && !jumping.current) fail();
      };
      try {
        attached = await attach(element, stream, { onFatal, onJump: jump });
      } catch {
        // The hls.js chunk could not be loaded.
        if (active) fail();
        return;
      }
      if (active) source.current = attached;
      else attached.detach();
    };
    void run();
    const timer = setInterval(() => void api.heartbeat(start.sessionId), HEARTBEAT_MS);
    return () => {
      active = false;
      clearInterval(timer);
      source.current?.detach();
      source.current = null;
    };
    // `fail` and `jump` read refs and set state, so they are left out: a new closure must not
    // re-attach hls.js.
  }, [api, attach, start]);

  return (
    <dialog
      ref={ref}
      className="player"
      aria-label={`Playing ${item.title}`}
      onClose={() => {
        const saved = save();
        void endSession();
        onClose(saved);
      }}
    >
      <button
        type="button"
        className="detail__close player__close"
        aria-label="Close player"
        onClick={() => ref.current?.close()}
      >
        ✕
      </button>
      {status.kind === 'error' && (
        <p className="player__error" role="alert">
          {status.message}
        </p>
      )}
      {status.kind === 'ready' && (
        <video
          ref={video}
          className="player__video"
          src={status.start.mode === 'direct' ? status.start.url : undefined}
          controls
          autoPlay={status.playing}
          onLoadedMetadata={seekToStart}
          onSeeked={positionKnown}
          onPlay={() => {
            // Also sent by Chromium at the end of a drag, which it starts by pausing.
            playing.current = true;
            if (jumping.current) video.current?.pause();
          }}
          onPause={() => void save()}
          onTimeUpdate={checkFinished}
          onEnded={() => {
            if (next === null) return;
            setOfferNext(true);
            // Only the video is in full screen: the button would stay hidden behind it (#648).
            if (document.fullscreenElement === video.current) void document.exitFullscreen();
          }}
          // In HLS mode hls.js reports fatal errors itself; a detach (re-render, close) also
          // fires `error` on the element and must not count as a failure.
          onError={status.start.mode === 'direct' ? fail : undefined}
        >
          {/* UC10: unshifted, the player's time is the film's time in every mode (ADR-0055). */}
          {subtitleTracks(item.streams).map((track) => (
            <track
              key={track.index}
              kind="subtitles"
              src={subtitleUrl(item.id, track.index, 0)}
              label={languageLabel(track.language) ?? `Track ${track.index + 1}`}
              srcLang={track.language ?? undefined}
            />
          ))}
        </video>
      )}
      {(status.kind === 'starting' || (status.kind === 'ready' && status.jumping)) && (
        <output className="player__status muted">Preparing playback…</output>
      )}
      {/* Announced when it appears: focus stays on the video (spec UC7). */}
      <div aria-live="polite" className="player__next">
        {offerNext && next !== null && (
          <button type="button" className="button" onClick={() => void playNext(next)}>
            Next episode: {next.title} ▶
          </button>
        )}
      </div>
    </dialog>
  );
}
