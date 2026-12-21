import { useEffect, useState } from 'react';
import { createMoviePlayback, moviePlaybackApi } from '../playback/movie-playback.js';
import type { MoviePlaybackApi } from '../playback/movie-playback.js';
import { RetrievedPlayerDialog } from '../playback/RetrievedPlayerDialog.js';

type Props = {
  readonly profileId: string;
  readonly tmdbId: number;
  readonly title: string;
  readonly api?: MoviePlaybackApi;
};

/** Keyed by profile/movie in the sheet; prefetch ownership survives StrictMode effect replay. */
export function MoviePlaybackControl({
  profileId,
  tmdbId,
  title,
  api = moviePlaybackApi,
}: Props): React.JSX.Element {
  const [owner, setOwner] = useState(() => createMoviePlayback(profileId, tmdbId, api));
  const [snapshot, setSnapshot] = useState(owner.snapshot);
  const [open, setOpen] = useState(false);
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
  const blocked = ['not_configured', 'not_allowed', 'unsupported', 'failed'].includes(state);
  const label = state === 'buffered' ? 'Play' : 'Prepare playback';
  const status =
    state === 'buffered'
      ? 'Ready to play.'
      : state === 'not_configured' || state === 'unsupported'
        ? 'Playback is not available for this film yet.'
        : state === 'not_allowed'
          ? 'This profile cannot prepare this film.'
          : state === 'failed'
            ? 'Playback preparation failed.'
            : state === 'busy'
              ? 'Waiting for a playback slot…'
              : state === 'loading'
                ? 'Checking playback…'
                : `Preparing playback: ${Math.floor(snapshot.readiness.fillRatio * 100)}%.`;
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
      <output className="muted retrieved-action__status">{status}</output>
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
