import { useEffect, useState } from 'react';
import { createMoviePlayback, moviePlaybackApi } from '../playback/movie-playback.js';
import type { MoviePlaybackApi, MoviePlaybackSnapshot } from '../playback/movie-playback.js';
import { RetrievedPlayerDialog } from '../playback/RetrievedPlayerDialog.js';

/** A server without retrieval answers at once; a busy one may take far longer (#605). */
const FIRST_ANSWER_GRACE_MS = 1000;

type Props = {
  readonly profileId: string;
  readonly tmdbId: number;
  readonly title: string;
  readonly api?: MoviePlaybackApi;
};

function statusText({ readiness, retrievalOff }: MoviePlaybackSnapshot): string {
  const { state, fillRatio } = readiness;
  if (retrievalOff && state === 'unavailable') return 'Film retrieval is unavailable for now.';
  switch (state) {
    case 'buffered':
      return 'Ready to play.';
    case 'not_configured':
      return 'This film cannot be played here.';
    case 'unsupported':
      return 'Playback is not available for this film yet.';
    case 'not_allowed':
      return 'This profile cannot prepare this film.';
    case 'failed':
      return 'Playback preparation failed.';
    case 'busy':
      return 'Waiting for a playback slot…';
    case 'loading':
      return 'Checking playback…';
    default:
      return `Preparing playback: ${Math.floor(fillRatio * 100)}%.`;
  }
}

/** Keyed by profile/movie in the sheet; prefetch ownership survives StrictMode effect replay. */
export function MoviePlaybackControl({
  profileId,
  tmdbId,
  title,
  api = moviePlaybackApi,
}: Props): React.JSX.Element | null {
  const [owner, setOwner] = useState(() => createMoviePlayback(profileId, tmdbId, api));
  const [snapshot, setSnapshot] = useState(owner.snapshot);
  const [open, setOpen] = useState(false);
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(true), FIRST_ANSWER_GRACE_MS);
    return () => clearTimeout(timer);
  }, []);
  useEffect(() => {
    const unsubscribe = owner.subscribe(setSnapshot);
    owner.retain();
    setSnapshot(owner.snapshot());
    const leave = () => {
      void owner.close();
    };
    window.addEventListener('pagehide', leave);
    const restore = (event: PageTransitionEvent) => {
      if (!event.persisted) return;
      void owner.close();
      const fresh = createMoviePlayback(profileId, tmdbId, api);
      setOpen(false);
      setSnapshot(fresh.snapshot());
      setOwner(fresh);
    };
    window.addEventListener('pageshow', restore);
    return () => {
      window.removeEventListener('pagehide', leave);
      window.removeEventListener('pageshow', restore);
      unsubscribe();
      owner.release();
    };
  }, [owner, api, profileId, tmdbId]);
  const state = snapshot.readiness.state;
  const blocked =
    (snapshot.retrievalOff && state === 'unavailable') ||
    ['not_allowed', 'unsupported', 'failed'].includes(state);
  const label = state === 'buffered' ? 'Play' : 'Prepare playback';
  if (!settled && state !== 'loading') setSettled(true);
  // No retrieval service: a button that can never work helps nobody, not even for the instant before
  // the first answer; the source line says why (#605). A slow answer keeps the early click (REQ-49).
  if (!open && (!settled || state === 'not_configured')) return null;
  async function restart(): Promise<void> {
    await owner.restart();
  }
  return (
    <div className="retrieved-action">
      <button
        type="button"
        className="button retrieved-action__button"
        disabled={blocked || open}
        onClick={() => {
          setOpen(true);
          owner.play();
        }}
      >
        <progress aria-hidden="true" max={1} value={snapshot.readiness.fillRatio} />
        <span>{label}</span>
      </button>
      <output className="muted retrieved-action__status">{statusText(snapshot)}</output>
      {state === 'failed' && (
        <button className="chip" type="button" onClick={() => owner.retry()}>
          Retry preparation
        </button>
      )}
      {open && (
        <RetrievedPlayerDialog
          title={title}
          snapshot={snapshot}
          api={api}
          onRetry={restart}
          onClose={() => {
            setOpen(false);
            void owner.stopPlayer();
          }}
        />
      )}
    </div>
  );
}
