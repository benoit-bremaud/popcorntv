/** Search is provisional: a found source is never a playable or admitted version (#437). */
export const SOURCE_SEARCH_STATES = [
  'idle',
  'searching',
  'sources_found',
  'inconclusive',
  'unsupported',
  'not_configured',
  'busy',
  'stopped',
] as const;

/** Closed set used by both the public response and its browser validator. */
export type SourceSearchState = (typeof SOURCE_SEARCH_STATES)[number];

/** Public source-search answer; source references and household activity stay server-side. */
export interface SourceSearchStatus {
  readonly state: SourceSearchState;
  readonly candidateCount: number;
  readonly retryAtMs: number | null;
}
