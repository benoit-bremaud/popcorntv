import { useEffect, useRef, useState } from 'react';
import { useHistoryLayer } from '../history-layer.js';
import { attachHls } from './hls-source.js';
import type { MoviePlaybackApi, MoviePlaybackSnapshot } from './movie-playback.js';

type Props = {
  readonly title: string;
  readonly snapshot: MoviePlaybackSnapshot;
  readonly api: MoviePlaybackApi;
  readonly onClose: () => void;
  readonly onRetry: () => Promise<void>;
  readonly attach?: typeof attachHls;
};

type Readiness = MoviePlaybackSnapshot['readiness'];

const TERMINAL_STATES = new Set<Readiness['state']>([
  'failed',
  'unsupported',
  'not_allowed',
  'not_configured',
]);

function preparationText(state: Readiness['state']): string {
  switch (state) {
    case 'not_allowed':
      return 'This profile cannot play this film.';
    case 'not_configured':
      return 'This film cannot be played here.';
    case 'unsupported':
      return 'This film is not available to play yet.';
    case 'failed':
      return 'Playback could not be prepared. You can try again.';
    case 'unavailable':
    case 'source_unavailable':
    case 'vpn_unavailable':
      return 'Playback preparation is temporarily unavailable. Trying again shortly…';
    case 'busy':
      return 'Playback is busy. Trying again shortly…';
    default:
      return 'Preparing playback…';
  }
}

function PreparationMessage({
  title,
  readiness,
  off,
  retrying,
  onRetry,
}: {
  readonly title: string;
  readonly readiness: Readiness;
  /** Retrieval is off until the next server start (#579), so nothing is being prepared. */
  readonly off: boolean;
  readonly retrying: boolean;
  readonly onRetry: () => Promise<void>;
}): React.JSX.Element {
  return (
    <div className="retrieved-player__message">
      <h2>{title}</h2>
      <output>
        {off ? 'Film retrieval is unavailable for now.' : preparationText(readiness.state)}
      </output>
      {!off && !TERMINAL_STATES.has(readiness.state) && (
        <progress aria-label="Playback preparation" max={1} value={readiness.fillRatio} />
      )}
      {readiness.state === 'failed' && (
        <button className="button" type="button" disabled={retrying} onClick={() => void onRetry()}>
          Retry
        </button>
      )}
    </div>
  );
}

/** How long a refused jump is explained (spec hls-transcode 5h). */
const REFUSED_MS = 5_000;
/** Playback without a wait after which the may-pause notice leaves the picture (#649). */
const STEADY_MS = 5_000;

/** The player's own return to the last picture, not a move of the viewer. */
function isReturn(toSec: number, shownSec: number): boolean {
  return Math.abs(toSec - shownSec) < 0.01;
}

function noticeText(interrupted: boolean, refused: boolean, waiting: boolean): string {
  if (interrupted)
    return 'Playback was interrupted. Buffered video can finish; retry starts from the beginning.';
  if (refused) return 'This part has not arrived yet.';
  if (waiting) return 'Waiting for more video…';
  return 'Playback may pause while more video arrives.';
}

function PlaybackNotice({
  mayPause,
  waiting,
  refused,
  interrupted,
  retrying,
  onRestart,
}: {
  readonly mayPause: boolean;
  readonly waiting: boolean;
  /** The viewer jumped past the part converted so far. */
  readonly refused: boolean;
  readonly interrupted: boolean;
  readonly retrying: boolean;
  readonly onRestart: () => Promise<void>;
}): React.JSX.Element | null {
  const stalled = interrupted || waiting;
  if (!mayPause && !stalled && !refused) return null;
  return (
    <div className="retrieved-player__notice">
      <output>{noticeText(interrupted, refused, waiting)}</output>
      {stalled && (
        <button className="chip" type="button" disabled={retrying} onClick={() => void onRestart()}>
          Play from beginning
        </button>
      )}
    </div>
  );
}

/** A retrieved session has no library ID; only verified HLS and owned captions reach this view. */
export function RetrievedPlayerDialog({
  title,
  snapshot,
  api,
  onClose,
  onRetry,
  attach = attachHls,
}: Props): React.JSX.Element {
  const dialog = useRef<HTMLDialogElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  useHistoryLayer(dialog);
  const [failedSession, setFailedSession] = useState<string | null>(null);
  const [waitingSession, setWaitingSession] = useState<string | null>(null);
  /** Session whose may-pause notice has been shown long enough. */
  const [informedSession, setInformedSession] = useState<string | null>(null);
  const steady = useRef<ReturnType<typeof setTimeout>>(undefined);
  const [retrying, setRetrying] = useState(false);
  const [refused, setRefused] = useState(false);
  /** Last position shown, to go back to after a refused jump. */
  const shown = useRef(0);
  const session = snapshot.session;
  const interrupted = session !== null && failedSession === session.playback.sessionId;
  const waiting = session !== null && waitingSession === session.playback.sessionId;
  const informed = session !== null && informedSession === session.playback.sessionId;
  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);
  useEffect(() => {
    const element = video.current;
    if (!session || !element) return;
    let active = true;
    let detach: (() => void) | undefined;
    let beating = false;
    let explained: ReturnType<typeof setTimeout> | undefined;
    shown.current = 0;
    /** The bytes come in order: no session can start further on (ADR-0055). */
    const refuse = (toSec: number) => {
      if (isReturn(toSec, shown.current)) return;
      element.currentTime = shown.current;
      setRefused(true);
      clearTimeout(explained);
      explained = setTimeout(() => setRefused(false), REFUSED_MS);
    };
    const fail = () => {
      if (active) setFailedSession(session.playback.sessionId);
    };
    const connect = async () => {
      try {
        const { url, startSec, offsetSec } = session.playback;
        const attached = await attach(
          element,
          { url, startSec, offsetSec, durationSec: session.durationSec },
          {
            onFatal: fail,
            onJump: refuse,
            onComplete: () => {
              if (active) setInformedSession(session.playback.sessionId);
            },
          },
        );
        if (active) detach = attached.detach;
        else attached.detach();
      } catch {
        fail();
      }
    };
    void connect();
    const timer = setInterval(() => {
      if (beating) return;
      beating = true;
      void (async () => {
        try {
          await api.heartbeat(session.playback.sessionId);
        } catch {
          /* log: n/a — idle cleanup remains the fallback. */
        } finally {
          beating = false;
        }
      })();
    }, 20_000);
    return () => {
      active = false;
      clearInterval(timer);
      clearTimeout(explained);
      clearTimeout(steady.current);
      setRefused(false);
      element.pause();
      detach?.();
    };
  }, [session, api, attach]);

  async function restart(): Promise<void> {
    if (retrying) return;
    setRetrying(true);
    setFailedSession(null);
    setWaitingSession(null);
    try {
      await onRetry();
    } finally {
      setRetrying(false);
    }
  }
  return (
    <dialog
      ref={dialog}
      className="player"
      aria-label={`${session ? 'Playing' : 'Preparing'} ${title}`}
      onClose={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <button
        type="button"
        className="detail__close player__close"
        aria-label="Close player"
        onClick={() => dialog.current?.close()}
      >
        ✕
      </button>
      {!session && (
        <PreparationMessage
          title={title}
          readiness={snapshot.readiness}
          off={snapshot.retrievalOff === true && snapshot.readiness.state === 'unavailable'}
          retrying={retrying}
          onRetry={restart}
        />
      )}
      {session && (
        <>
          <video // NOSONAR: the French track below is a translation, so its kind is subtitles
            ref={video}
            className="player__video"
            aria-label={title}
            controls
            autoPlay
            onTimeUpdate={(event) => {
              const element = event.currentTarget;
              if (!element.seeking) shown.current = element.currentTime;
            }}
            onSeeking={(event) => {
              if (!isReturn(event.currentTarget.currentTime, shown.current)) setRefused(false);
            }}
            onWaiting={() => {
              clearTimeout(steady.current);
              setWaitingSession(session.playback.sessionId);
            }}
            onPause={() => clearTimeout(steady.current)}
            onPlaying={() => {
              const { sessionId } = session.playback;
              setWaitingSession((current) => (current === sessionId ? null : current));
              clearTimeout(steady.current);
              steady.current = setTimeout(() => setInformedSession(sessionId), STEADY_MS);
            }}
            onError={() => setFailedSession(session.playback.sessionId)}
          >
            <track
              kind="subtitles"
              label="French"
              srcLang="fr"
              src={session.subtitle.url}
              default
            />
          </video>
          <PlaybackNotice
            mayPause={session.playbackMayPause && !informed}
            waiting={waiting}
            refused={refused}
            interrupted={interrupted}
            retrying={retrying}
            onRestart={restart}
          />
        </>
      )}
    </dialog>
  );
}
