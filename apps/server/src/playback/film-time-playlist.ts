import { SEGMENT_SECONDS } from './ffmpeg-args.js';

/** Address of the gap segments; never requested by a player that knows the tag, never served. */
const GAP_URI = 'gap.ts';
/** First protocol version that defines `#EXT-X-GAP`. */
const GAP_VERSION = 8;

function raised(playlist: string, tag: string, least: number): string {
  return playlist.replace(
    new RegExp(String.raw`^#EXT-X-${tag}:(\d+)`, 'm'),
    (_line, value: string) => `#EXT-X-${tag}:${Math.max(least, Number(value))}`,
  );
}

/**
 * The playlist FFmpeg wrote, moved to the film's time (ADR-0055, spec hls-transcode §2.4): the
 * part before `offsetSec` is declared as a gap. The gap depends on `offsetSec` only: FFmpeg
 * raises its target duration while it writes, and hls.js stops for good when a segment it
 * already knows changes number. Unchanged from 0, or before the first segment. Pure.
 */
export function withFilmTime(playlist: string, offsetSec: number): string {
  const first = playlist.indexOf('#EXTINF');
  if (offsetSec <= 0 || first === -1) return playlist;
  const count = Math.ceil(offsetSec / SEGMENT_SECONDS);
  const gap = Array.from({ length: count }, (_, index) => {
    const duration = Math.min(SEGMENT_SECONDS, offsetSec - index * SEGMENT_SECONDS);
    return `#EXT-X-GAP\n#EXTINF:${duration.toFixed(6)},\n${GAP_URI}\n`;
  }).join('');
  const header = raised(
    raised(playlist.slice(0, first), 'TARGETDURATION', SEGMENT_SECONDS),
    'VERSION',
    GAP_VERSION,
  );
  return `${header}${gap}#EXT-X-DISCONTINUITY\n${playlist.slice(first)}`;
}
