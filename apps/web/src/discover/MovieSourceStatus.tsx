import { useEffect, useState } from 'react';
import type { SourceSearchState } from '@popcorntv/shared';
import type { DiscoverApi } from './discover-api.js';

type Props = {
  readonly profileId: string;
  readonly tmdbId: number;
  readonly search: DiscoverApi['sources'];
};

const labels: Record<SourceSearchState | 'failed' | 'loading', string> = {
  idle: 'Source search is waiting.',
  searching: 'A source search is already in progress. Check again shortly.',
  loading: 'Searching sources…',
  sources_found: 'Sources found. Playback preparation is not available yet.',
  inconclusive: 'No confirmed source yet. You can check again later.',
  unsupported: 'This film cannot be matched to a source yet.',
  not_configured: 'Source search is not configured.',
  busy: 'Source search is busy. Try again shortly.',
  stopped: 'Source search stopped. Try again later.',
  failed: 'Sources could not be checked. Try again later.',
};

/** Minimal current-sheet wiring; source discovery never advertises a playable title. */
export function MovieSourceStatus({ profileId, tmdbId, search }: Props): React.JSX.Element {
  const [state, setState] = useState<SourceSearchState | 'failed' | 'loading'>('loading');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setState('loading');
    search(profileId, tmdbId).then(
      (answer) => {
        if (live) setState(answer.state);
      },
      () => {
        if (live) setState('failed');
      },
    );
    return () => {
      live = false;
    };
  }, [profileId, tmdbId, search, attempt]);

  return (
    <div>
      <p role="status">{labels[state]}</p>
      {['idle', 'searching', 'inconclusive', 'busy', 'stopped', 'failed'].includes(state) && (
        <button type="button" className="chip" onClick={() => setAttempt((value) => value + 1)}>
          Check sources again
        </button>
      )}
    </div>
  );
}
