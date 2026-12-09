/**
 * Demuxers FFmpeg may use on a library file (ADR-0028): the containers of the scanner's
 * `SUPPORTED_EXTENSIONS`, plus MPEG-TS, the content of files remuxed from a TS under another
 * name (ADR-0023). None of them opens another file or URL, unlike the manifest and concat
 * demuxers FFmpeg would pick by content for a crafted file.
 */
export const INPUT_FORMATS = ['matroska', 'mov', 'avi', 'mpegts'] as const;

/**
 * Options placed right before every `-i` of an FFmpeg or ffprobe call (ADR-0028): the input
 * may only be read through the `file` protocol (no network, no pipe) and only by a
 * whitelisted container demuxer.
 * External subtitle probes opt into SRT/WebVTT only; video inputs keep their own list.
 */
export function localInputArgs(kind: 'video' | 'subtitle' = 'video'): string[] {
  const formats = kind === 'subtitle' ? ['srt', 'webvtt'] : INPUT_FORMATS;
  return ['-protocol_whitelist', 'file', '-format_whitelist', formats.join(',')];
}
