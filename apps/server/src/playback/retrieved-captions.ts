/** Parse a bounded plain WebVTT cue set; completeness/language remain trusted admission evidence. */
export function normalizeRetrievedCaptions(
  text: string,
  durationSec: number,
  expectedCues?: number,
): string | undefined {
  if (
    typeof text !== 'string' ||
    Buffer.byteLength(text) > 1024 * 1024 ||
    !Number.isFinite(durationSec) ||
    durationSec <= 0 ||
    hasUnsafeControls(text)
  )
    return undefined;
  const normalized = text.replace(/^\uFEFF/u, '').replaceAll('\r\n', '\n');
  const [header, ...blocks] = normalized.trim().split(/\n{2,}/);
  if (!header || !/^WEBVTT(?:[ \t][^\n]*)?$/u.test(header)) return undefined;
  const stamp = String.raw`(?:(\d{2,}):)?([0-5]\d):([0-5]\d)\.(\d{3})`;
  const timing = new RegExp(String.raw`^${stamp} --> ${stamp}(?:[ \t].*)?$`, 'u');
  let cues = 0;
  for (const block of blocks) {
    if (/^NOTE(?:[ \t\n]|$)/u.test(block)) continue;
    const lines = block.split('\n');
    const index = lines[0]?.includes('-->') ? 0 : 1;
    const match = timing.exec(lines[index] ?? '');
    if (!match || lines.length <= index + 1) return undefined;
    const seconds = (offset: number) =>
      Number(match[offset] ?? 0) * 3600 +
      Number(match[offset + 1]) * 60 +
      Number(match[offset + 2]) +
      Number(match[offset + 3]) / 1000;
    const start = seconds(1);
    const end = seconds(5);
    if (!Number.isFinite(start) || !Number.isFinite(end) || start >= end || end > durationSec + 1)
      return undefined;
    cues += 1;
  }
  return cues > 0 && (expectedCues === undefined || cues === expectedCues)
    ? `${normalized.trim()}\n`
    : undefined;
}
function hasUnsafeControls(text: string): boolean {
  for (let index = 0; index < text.length; index += 1) {
    const code = text.codePointAt(index) ?? 0;
    if (code < 32 && ![9, 10, 13].includes(code)) return true;
  }
  return false;
}
