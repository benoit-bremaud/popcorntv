import type { StreamInfo } from './index.js';
import type { PlaybackStart } from './playback.js';

/** Live browser preparations renew within this deadline; private playback demand is session-owned. */
export const RETRIEVAL_CONSUMER_LEASE_MS = 60_000;

/** Safe sheet observation; a full buffer does not itself open a decoder or playback lease. */
export type RetrievedMovieReadiness =
  | Exclude<RetrievedMovieStart, { readonly state: 'ready' }>
  | {
      readonly state: 'buffered';
      readonly fillRatio: 1;
      readonly retryAtMs: null;
      readonly playbackMayPause: boolean;
    };

/** Retrieved-film start result; readiness observations never expose source or generation IDs. */
export type RetrievedMovieStart =
  | {
      readonly state: 'ready';
      readonly playback: Extract<PlaybackStart, { readonly mode: 'hls' }>;
      readonly durationSec: number;
      readonly playbackMayPause: boolean;
      readonly subtitle: { readonly language: 'fr'; readonly url: string };
    }
  | {
      readonly state:
        | 'not_configured'
        | 'not_allowed'
        | 'waiting'
        | 'unsupported'
        | 'busy'
        | 'unavailable'
        | 'source_unavailable'
        | 'vpn_unavailable';
      readonly fillRatio: number;
      readonly retryAtMs: number | null;
    };

/** Tunable estimates from ADR-0044; callers may qualify different values on staging. */
export interface StartBufferSettings {
  readonly floorSec: number;
  readonly margin: number;
  readonly maxBytes: number;
  readonly maxFileRatio: number;
}

/** Startup defaults, not a guarantee against stalls or variable-bitrate bursts. */
export const DEFAULT_START_BUFFER_SETTINGS: Readonly<StartBufferSettings> = Object.freeze({
  floorSec: 30,
  margin: 1.25,
  maxBytes: 1024 ** 3,
  maxFileRatio: 0.1,
});

/** Caller supplies fresh sustained throughput and verified coverage from the start position. */
export interface StartBufferObservation {
  readonly fileSizeBytes: number;
  readonly durationSec: number;
  readonly startSec: number;
  /** Bits/s, not the bytes/s used by version ranking. Null means unknown or stale. */
  readonly measuredBitsPerSec: number | null;
  /** Verified contiguous bytes from startSec, never the total downloaded bytes. */
  readonly verifiedContiguousBytes: number;
}

/** Buffer sizing only: full never authorizes media admission, verified reads or playback. */
export interface StartBufferTarget {
  readonly targetBytes: number;
  readonly full: boolean;
  readonly fillRatio: number;
  readonly playbackMayPause: boolean;
}

/** Remove accumulated roundoff without rounding all fractional targets up or down. */
function normalizeByteEstimate(bytes: number): number {
  const integer = Math.round(bytes);
  const error = Math.abs(bytes - integer);
  // A few arithmetic operations can straddle a whole byte. Keep zero/sub-byte
  // targets and meaningful fractions, even where a relative bound grows large.
  return integer > 0 && error < 0.25 && error <= 8 * Number.EPSILON * bytes ? integer : bytes;
}

/**
 * Size the startup span using average bitrate (size/duration) and ADR-0044's formula.
 * The remaining media bounds the need at EOF; the two configured caps may override
 * the floor. Near-integral estimates are normalized for floating-point roundoff;
 * other byte targets remain fractional and integer coverage must reach them.
 * Unknown speed uses the floor. Each call recomputes the answer without a latch.
 * Invalid observations/settings or unrepresentable arithmetic throw RangeError.
 */
export function startBufferTarget(
  observation: StartBufferObservation,
  settings: Readonly<StartBufferSettings> = DEFAULT_START_BUFFER_SETTINGS,
): StartBufferTarget {
  const { floorSec, margin, maxBytes, maxFileRatio } = settings;
  if (
    !Number.isFinite(floorSec) ||
    floorSec <= 0 ||
    !Number.isFinite(margin) ||
    margin < 1 ||
    !Number.isSafeInteger(maxBytes) ||
    maxBytes <= 0 ||
    !Number.isFinite(maxFileRatio) ||
    maxFileRatio <= 0 ||
    maxFileRatio > 1
  )
    throw new RangeError('Invalid start buffer settings');

  const { fileSizeBytes, durationSec, startSec, measuredBitsPerSec, verifiedContiguousBytes } =
    observation;
  if (
    !Number.isSafeInteger(fileSizeBytes) ||
    fileSizeBytes <= 0 ||
    !Number.isFinite(durationSec) ||
    durationSec <= 0 ||
    !Number.isFinite(startSec) ||
    startSec < 0 ||
    startSec > durationSec ||
    (measuredBitsPerSec !== null &&
      (!Number.isFinite(measuredBitsPerSec) || measuredBitsPerSec < 0)) ||
    !Number.isSafeInteger(verifiedContiguousBytes) ||
    verifiedContiguousBytes < 0 ||
    verifiedContiguousBytes > fileSizeBytes
  )
    throw new RangeError('Invalid start buffer observation');

  const bytesPerSec = fileSizeBytes / durationSec;
  const safeBitsPerSec = bytesPerSec * 8 * margin;
  if (!Number.isFinite(safeBitsPerSec) || safeBitsPerSec <= 0)
    throw new RangeError('Unrepresentable start buffer bitrate');
  const remainingSec = durationSec - startSec;
  // Subtract rates before dividing to avoid cancellation near the safety threshold.
  const deficit =
    measuredBitsPerSec === null
      ? 0
      : Math.max(0, (safeBitsPerSec - measuredBitsPerSec) / safeBitsPerSec);
  const needSec = Math.min(remainingSec, floorSec + remainingSec * deficit);
  const needBytes = normalizeByteEstimate(Math.min(fileSizeBytes, needSec * bytesPerSec));
  const capBytes = normalizeByteEstimate(Math.min(maxBytes, fileSizeBytes * maxFileRatio));
  const targetBytes = Math.min(needBytes, capBytes);
  if (!Number.isFinite(targetBytes) || (targetBytes <= 0 && remainingSec > 0))
    throw new RangeError('Unrepresentable start buffer target');
  return {
    targetBytes,
    full: verifiedContiguousBytes >= targetBytes,
    fillRatio: targetBytes === 0 ? 1 : Math.min(1, verifiedContiguousBytes / targetBytes),
    playbackMayPause: needBytes > capBytes,
  };
}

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
/** Consumer-private scheduling state; buffered does not authorize media byte access. */
export interface RetrievalQueueStatus {
  readonly state:
    | 'not_configured'
    | 'queued'
    | 'retrieving'
    | 'buffered'
    | 'source_unavailable'
    | 'vpn_unavailable'
    | 'not_allowed'
    | 'stopped'
    | 'busy'
    | 'unavailable';
  readonly reason: RetrievalQueueReason | null;
  readonly retryAtMs: number | null;
}

export type RetrievalQueueReason =
  | 'account_quota'
  | 'global_quota'
  | 'bandwidth_unavailable'
  | 'retrying'
  /** Retrieval is off until the next server start, so asking again is useless (#579). */
  | 'startup_refused';
