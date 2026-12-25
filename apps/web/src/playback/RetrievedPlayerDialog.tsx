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
    case 'unsupported':
    case 'not_configured':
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

function noticeText(interrupted: boolean, waiting: boolean): string {
  if (interrupted)
    return 'Playback was interrupted. Buffered video can finish; retry starts from the beginning.';
  if (waiting) return 'Waiting for more video…';
  return 'Playback may pause while more video arrives.';
}

function PlaybackNotice({
  mayPause,
  waiting,
  interrupted,
  retrying,
  onRestart,
}: {
  readonly mayPause: boolean;
  readonly waiting: boolean;
  readonly interrupted: boolean;
  readonly retrying: boolean;
  readonly onRestart: () => Promise<void>;
}): React.JSX.Element | null {
  const stalled = interrupted || waiting;
  if (!mayPause && !stalled) return null;
  return (
    <div className="retrieved-player__notice">
      <output>{noticeText(interrupted, waiting)}</output>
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
  const [retrying, setRetrying] = useState(false);
  const session = snapshot.session;
  const interrupted = session !== null && failedSession === session.playback.sessionId;
  const waiting = session !== null && waitingSession === session.playback.sessionId;
  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);
  useEffect(() => {
    const element = video.current;
    if (!session || !element) return;
    let active = true;
    let detach: (() => void) | undefined;
    let beating = false;
    const fail = () => {
      if (active) setFailedSession(session.playback.sessionId);
    };
    const connect = async () => {
      try {
        const cleanup = await attach(element, session.playback.url, fail);
        if (active) detach = cleanup;
        else cleanup();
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
            onWaiting={() => setWaitingSession(session.playback.sessionId)}
            onPlaying={() =>
              setWaitingSession((current) =>
                current === session.playback.sessionId ? null : current,
              )
            }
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
            mayPause={session.playbackMayPause}
            waiting={waiting}
            interrupted={interrupted}
            retrying={retrying}
            onRestart={restart}
          />
        </>
      )}
    </dialog>
  );
}
