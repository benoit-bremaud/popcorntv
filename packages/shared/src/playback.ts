import type { Media, StreamInfo } from './index.js';

/** Outcome of the direct-play check (spec direct-play §2, ADR-0005). */
export type PlaybackDecision =
  { readonly mode: 'direct'; readonly mime: string } | { readonly mode: 'unsupported' };

/** The browser's answer for a MIME string: `HTMLVideoElement.canPlayType` in the web app. */
export type CanPlay = (mime: string) => string;

type Container = 'mp4' | 'webm';

const CONTAINERS: Readonly<Partial<Record<string, Container>>> = {
  mp4: 'mp4',
  m4v: 'mp4',
  webm: 'webm',
};

/** RFC 6381 codec strings per container; a codec missing here is never played directly. */
const CODECS: Readonly<Record<Container, Readonly<Partial<Record<string, string>>>>> = {
  mp4: {
    h264: 'avc1.640028',
    hevc: 'hvc1.1.6.L120.90',
    av1: 'av01.0.08M.08',
    vp9: 'vp09.00.40.08',
    aac: 'mp4a.40.2',
    mp3: 'mp4a.6B',
    opus: 'opus',
    flac: 'flac',
  },
  webm: { vp8: 'vp8', vp9: 'vp9', av1: 'av01.0.08M.08', opus: 'opus', vorbis: 'vorbis' },
};

const UNSUPPORTED: PlaybackDecision = { mode: 'unsupported' };

function containerOf(relativePath: string | null): Container | null {
  const extension = relativePath?.split('.').pop()?.toLowerCase() ?? '';
  return CONTAINERS[extension] ?? null;
}

function firstOfType(streams: readonly StreamInfo[], type: StreamInfo['type']): StreamInfo | null {
  return streams.find((stream) => stream.type === type) ?? null;
}

/**
 * The MIME string of a file the browser could decode without transcoding, or null: known
 * container from the extension, a video stream, and known codecs for the first video and
 * the first audio stream. Pure, so the server can reuse it for #8.
 */
export function directPlayMime(media: Pick<Media, 'relativePath' | 'streams'>): string | null {
  const container = containerOf(media.relativePath);
  if (container === null) return null;
  const video = firstOfType(media.streams, 'video');
  if (video === null) return null;
  const audio = firstOfType(media.streams, 'audio');
  const selected = audio === null ? [video] : [video, audio];
  const codecs = selected.map((stream) => CODECS[container][stream.codec.toLowerCase()]);
  if (codecs.includes(undefined)) return null;
  return `video/${container}; codecs="${codecs.join(', ')}"`;
}

/** Direct play when the browser answers `maybe` or `probably` for the file's MIME string. */
export function decidePlayback(
  media: Pick<Media, 'relativePath' | 'streams'>,
  canPlay: CanPlay,
): PlaybackDecision {
  const mime = directPlayMime(media);
  if (mime === null || canPlay(mime) === '') return UNSUPPORTED;
  return { mode: 'direct', mime };
}

/** Body of `POST /playback/sessions` (spec hls-transcode §2.1, ADR-0006 §6). */
export interface PlaybackSessionBody {
  readonly mediaId: string;
  /** The browser's own `decidePlayback(...).mode === 'direct'`; the server confirms it. */
  readonly directPlay: boolean;
  /** Where to resume, in seconds of media time (spec resume-playback §2.2); default 0. */
  readonly startSec?: number;
  /**
   * Audio track to play, numbered among the file's audio streams (spec audio-track R2);
   * default 0. Any other track is served through HLS (ADR-0019).
   */
  readonly audioIndex?: number;
}

/** One audio track of a file, numbered among its audio streams (spec audio-track R1). */
export interface AudioTrack {
  readonly index: number;
  readonly codec: string;
  readonly language: string | null;
}

/** The audio tracks of a file, in stream order. Pure. */
export function audioTracks(streams: readonly StreamInfo[]): AudioTrack[] {
  return streams
    .filter((stream) => stream.type === 'audio')
    .map((stream, index) => ({
      index,
      codec: stream.codec.toLowerCase(),
      language: stream.language,
    }));
}

/** The audio index a file actually plays: `index` when it exists, else the first. Pure. */
export function effectiveAudioIndex(streams: readonly StreamInfo[], index: number): number {
  return index < audioTracks(streams).length ? index : 0;
}

/**
 * The index of the chosen track in a file: the same index when it has the chosen language there
 * (always true on the file it was chosen on, #661), else the first track of that language (Next
 * episode), else the same index; the first when absent. Pure.
 */
export function matchAudioTrack(streams: readonly StreamInfo[], chosen: AudioTrack): number {
  if (chosen.language !== null) {
    const sameLanguage = audioTracks(streams).filter((track) => track.language === chosen.language);
    const same = sameLanguage.find((track) => track.index === chosen.index) ?? sameLanguage[0];
    if (same !== undefined) return same.index;
  }
  return effectiveAudioIndex(streams, chosen.index);
}

/**
 * Response of `POST /playback/sessions`: 200 direct (no session) or 201 HLS session.
 * `offsetSec` is the media time at which the converted part starts: 0 for direct play; the
 * player's own time is the film's time in every mode (ADR-0055). For HLS, where FFmpeg really
 * started: `startSec` when the video is re-encoded, the keyframe FFmpeg's seek landed on when it
 * is copied (ADR-0023), possibly fractional and up to one GOP before `startSec`.
 * `startSec` is the effective resume point: 0 when the asked one was at or past the end.
 */
export type PlaybackStart =
  | {
      readonly mode: 'direct';
      readonly url: string;
      readonly mime: string;
      readonly startSec: number;
      readonly offsetSec: number;
    }
  | {
      readonly mode: 'hls';
      readonly sessionId: string;
      readonly url: string;
      readonly startSec: number;
      readonly offsetSec: number;
    };

/** Share of the duration after which a title counts as watched (spec resume-playback R4). */
export const FINISHED_RATIO = 0.9;

/** True when the position reached 90 % of a known, positive duration. Pure. */
export function isFinished(progress: {
  readonly positionSec: number;
  readonly durationSec: number | null;
}): boolean {
  const { positionSec, durationSec } = progress;
  return durationSec !== null && durationSec > 0 && positionSec >= FINISHED_RATIO * durationSec;
}

/** Body of `PUT /profiles/:profileId/media/:id/progress`: whole seconds of media time. */
export interface ProgressBody {
  readonly positionSec: number;
}

/** One row of `GET /profiles/:profileId/progress` (class diagram `WatchProgress`). */
export interface WatchProgress {
  readonly mediaId: string;
  readonly positionSec: number;
  readonly durationSec: number | null;
  /** ≥ 90 % of the duration, or marked watched by hand (spec watched-marks R1). */
  readonly finished: boolean;
  /** ISO timestamp of the last save. */
  readonly updatedAt: string;
}
