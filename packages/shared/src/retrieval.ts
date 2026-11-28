import type { StreamInfo } from './index.js';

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

/** Missing target properties, in display order (ADR-0046); never a source rejection. */
export type VersionDegradationReason =
  | 'resolution_below_quality'
  | 'missing_original_audio'
  | 'missing_french_audio'
  | 'missing_french_subtitles';

/** Conformity concerns an admitted version; it does not assert playback readiness. */
export type VersionVerdict =
  | { readonly state: 'conforming'; readonly reasons: readonly [] }
  | { readonly state: 'degraded'; readonly reasons: readonly VersionDegradationReason[] };

/** Probe evidence for one video, never the union of unrelated files in a source. */
export interface VersionEvidence {
  readonly streams: readonly StreamInfo[];
  readonly originalLanguage: string | null;
  /** Only subtitles probed and explicitly associated with this video may appear here. */
  readonly externalSubtitleLanguages?: readonly (string | null)[];
}

const LANGUAGE_NAMES = new Intl.DisplayNames(['en'], { type: 'language', fallback: 'none' });

/** Canonicalize ISO language aliases and regional tags; unknown metadata proves nothing. */
function language(code: string | null): string | undefined {
  if (code === null || code.trim() === '') return undefined;
  try {
    const tag = new Intl.Locale(code.trim()).language;
    if (['und', 'mul', 'zxx', 'mis'].includes(tag)) return undefined;
    // Locale accepts syntactically valid unassigned/private tags and the word "unknown".
    // Unnamed languages stay degraded rather than turning matching unknown tags into proof.
    return LANGUAGE_NAMES.of(tag) === undefined ? undefined : tag;
  } catch {
    return undefined;
  }
}

/** Pure target check: 720p by default, original/French audio and French subtitles. */
export function versionVerdict(evidence: VersionEvidence, quality = 720): VersionVerdict {
  if (!Number.isSafeInteger(quality) || quality < 720)
    throw new RangeError('Version quality must be an integer of at least 720');
  const reasons: VersionDegradationReason[] = [];
  const video = evidence.streams.find((stream) => stream.type === 'video');
  if (
    video?.height === null ||
    video?.height === undefined ||
    !Number.isFinite(video.height) ||
    video.height < quality
  )
    reasons.push('resolution_below_quality');
  const audio = evidence.streams.filter((stream) => stream.type === 'audio');
  const original = language(evidence.originalLanguage);
  if (original === undefined || !audio.some((stream) => language(stream.language) === original))
    reasons.push('missing_original_audio');
  if (!audio.some((stream) => language(stream.language) === 'fr'))
    reasons.push('missing_french_audio');
  const subtitles = evidence.streams.filter((stream) => stream.type === 'subtitle');
  if (
    !subtitles.some((stream) => language(stream.language) === 'fr') &&
    !evidence.externalSubtitleLanguages?.some((code) => language(code) === 'fr')
  )
    reasons.push('missing_french_subtitles');
  return reasons.length === 0
    ? { state: 'conforming', reasons: [] }
    : { state: 'degraded', reasons };
}

/** Ranking inputs use measured bytes/s, never an advertised rate or a release-name guess. */
export interface RankedVersion {
  readonly verdict: VersionVerdict;
  readonly measuredBytesPerSec: number | null;
  readonly peers: number | null;
}

/** A missing, negative or non-finite observation ranks after every valid observation. */
function measured(value: number | null): number {
  return value !== null && Number.isFinite(value) && value >= 0 ? value : -1;
}

/**
 * Fastest conforming first; unknown speed follows measured zero, peers break ties.
 * Full ties preserve input order. Neither input nor verdicts are mutated, and a
 * degraded version is never selected automatically, even when it is faster.
 */
export function rankVersions<T extends RankedVersion>(
  versions: readonly T[],
): {
  readonly selected: T | null;
  readonly conforming: readonly T[];
  readonly degraded: readonly T[];
} {
  const sorted = [...versions].sort(
    (a, b) =>
      measured(b.measuredBytesPerSec) - measured(a.measuredBytesPerSec) ||
      measured(b.peers) - measured(a.peers),
  );
  const conforming = sorted.filter((version) => version.verdict.state === 'conforming');
  return {
    selected: conforming[0] ?? null,
    conforming,
    degraded: sorted.filter((version) => version.verdict.state === 'degraded'),
  };
}
