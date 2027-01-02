import { useEffect, useState } from 'react';
import type { SourceSearchState } from '@popcorntv/shared';
import type { DiscoverApi } from './discover-api.js';

type Props = {
  readonly profileId: string;
  readonly tmdbId: number;
  readonly search: DiscoverApi['sources'];
  /** An owner can act on a missing service; a viewer only learns that the film cannot play (#605). */
  readonly owner?: boolean;
};

const labels: Record<SourceSearchState | 'failed' | 'loading', string> = {
  idle: 'Source search is waiting.',
  searching: 'A source search is already in progress. Check again shortly.',
  loading: 'Searching sources…',
  sources_found: 'Sources found. Playback readiness is checked separately.',
  inconclusive: 'No confirmed source yet. You can check again later.',
  unsupported: 'This film cannot be matched to a source yet.',
  not_configured: 'This film cannot be played here.',
  busy: 'Source search is busy. Try again shortly.',
  stopped: 'Source search stopped. Try again later.',
  failed: 'Sources could not be checked. Try again later.',
};

/** Minimal current-sheet wiring; source discovery never advertises a playable title. */
export function MovieSourceStatus({
  profileId,
  tmdbId,
  search,
  owner = false,
}: Props): React.JSX.Element {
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
      <output>
        {state === 'not_configured' && owner
          ? 'Film retrieval is not configured on this server.'
          : labels[state]}
      </output>
      {['idle', 'searching', 'inconclusive', 'busy', 'stopped', 'failed'].includes(state) && (
        <button type="button" className="chip" onClick={() => setAttempt((value) => value + 1)}>
          Check sources again
        </button>
      )}
    </div>
  );
}
