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
  const terminal = ['failed', 'unsupported', 'not_allowed', 'not_configured'].includes(
    snapshot.readiness.state,
  );
  const message =
    snapshot.readiness.state === 'not_allowed'
      ? 'This profile cannot play this film.'
      : snapshot.readiness.state === 'unsupported' || snapshot.readiness.state === 'not_configured'
        ? 'This film is not available to play yet.'
        : snapshot.readiness.state === 'failed'
          ? 'Playback could not be prepared. You can try again.'
          : snapshot.readiness.state === 'source_unavailable' ||
              snapshot.readiness.state === 'vpn_unavailable'
            ? 'Playback preparation is temporarily unavailable. Trying again shortly…'
            : snapshot.readiness.state === 'busy'
              ? 'Playback is busy. Trying again shortly…'
              : 'Preparing playback…';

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
        <div className="retrieved-player__message">
          <h2>{title}</h2>
          <p role="status">{message}</p>
          {!terminal && (
            <progress
              aria-label="Playback preparation"
              max={1}
              value={snapshot.readiness.fillRatio}
            />
          )}
          {terminal && snapshot.readiness.state === 'failed' && (
            <button
              className="button"
              type="button"
              disabled={retrying}
              onClick={() => void restart()}
            >
              Retry
            </button>
          )}
        </div>
      )}
      {session && (
        <>
          <video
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
          {(session.playbackMayPause || waiting || interrupted) && (
            <div className="retrieved-player__notice">
              <p role="status">
                {interrupted
                  ? 'Playback was interrupted. Buffered video can finish; retry starts from the beginning.'
                  : waiting
                    ? 'Waiting for more video…'
                    : 'Playback may pause while more video arrives.'}
              </p>
              {(interrupted || waiting) && (
                <button
                  className="chip"
                  type="button"
                  disabled={retrying}
                  onClick={() => void restart()}
                >
                  Play from beginning
                </button>
              )}
            </div>
          )}
        </>
      )}
    </dialog>
  );
}
