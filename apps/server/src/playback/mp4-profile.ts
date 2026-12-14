import { MAX_PROBE_PREFIX_BYTES } from './verified-ffprobe.js';

interface Box {
  readonly type: string;
  readonly start: number;
  readonly data: number;
  readonly end: number;
}
export interface ClearMp4Profile {
  readonly videoTracks: number;
  readonly audioTracks: number;
  readonly subtitleTracks: number;
  readonly prefixCueCount?: number;
}

/** Conservative non-fragmented first profile; absence of DRM declarations is not proof of valid samples. */
export function clearMp4Profile(
  input: Uint8Array,
  partialFileSize?: number,
): ClearMp4Profile | undefined {
  const bytes = Buffer.from(input);
  if (bytes.length > MAX_PROBE_PREFIX_BYTES) return undefined;
  let count = 0;
  function boxes(start: number, end: number): Box[] {
    const result: Box[] = [];
    for (let at = start; at < end;) {
      if (++count > 4096 || end - at < 8) throw new Error('MP4 box budget');
      let size = bytes.readUInt32BE(at);
      let header = 8;
      if (size === 1) {
        if (end - at < 16) throw new Error('MP4 truncated wide box');
        const wide = bytes.readBigUInt64BE(at + 8);
        if (wide > BigInt(Number.MAX_SAFE_INTEGER)) throw new Error('MP4 wide box');
        size = Number(wide);
        header = 16;
      }
      if (size < header || size > end - at) throw new Error('MP4 box bounds');
      result.push({
        type: bytes.toString('latin1', at + 4, at + 8),
        start: at,
        data: at + header,
        end: at + size,
      });
      at += size;
    }
    return result;
  }
  function children(box: Box, allowed: readonly string[]): Box[] {
    const entries = boxes(box.data, box.end);
    if (entries.some((entry) => !allowed.includes(entry.type)))
      throw new Error('Unsupported MP4 structure');
    return entries;
  }
  function one(entries: readonly Box[], type: string): Box {
    const selected = entries.filter((entry) => entry.type === type);
    if (selected.length !== 1 || !selected[0]) throw new Error('Ambiguous MP4 structure');
    return selected[0];
  }
  function references(dinf: Box): void {
    const dref = one(children(dinf, ['dref']), 'dref');
    if (
      dref.end - dref.data < 8 ||
      bytes.readUInt32BE(dref.data) !== 0 ||
      bytes.readUInt32BE(dref.data + 4) !== 1
    )
      throw new Error('Unsupported MP4 references');
    const refs = boxes(dref.data + 8, dref.end);
    if (refs.length !== 1) throw new Error('Ambiguous MP4 reference');
    const ref = one(refs, 'url ');
    if (ref.end - ref.data !== 4 || bytes.readUInt32BE(ref.data) !== 1)
      throw new Error('External MP4 reference');
  }
  function description(stsd: Box): 'avc1' | 'mp4a' | 'tx3g' {
    if (
      stsd.end - stsd.data < 8 ||
      bytes.readUInt32BE(stsd.data) !== 0 ||
      bytes.readUInt32BE(stsd.data + 4) !== 1
    )
      throw new Error('Unsupported sample descriptions');
    const entries = boxes(stsd.data + 8, stsd.end);
    const sample = entries[0];
    if (
      entries.length !== 1 ||
      !sample ||
      sample.end - sample.data < 8 ||
      bytes.readUInt16BE(sample.data + 6) !== 1
    )
      throw new Error('Invalid sample description');
    const type = sample.type;
    const fixed = type === 'avc1' ? 78 : type === 'mp4a' ? 28 : type === 'tx3g' ? 38 : 0;
    if (!fixed || sample.end - sample.data < fixed)
      throw new Error('Protected or unsupported sample');
    if (type === 'mp4a' && bytes.readUInt16BE(sample.data + 8) !== 0)
      throw new Error('Unsupported audio version');
    const extra = boxes(sample.data + fixed, sample.end);
    const allowed =
      type === 'avc1'
        ? ['avcC', 'btrt', 'pasp', 'colr', 'clap', 'fiel']
        : type === 'mp4a'
          ? ['esds', 'btrt']
          : ['ftab', 'btrt'];
    if (extra.some((entry) => !allowed.includes(entry.type)))
      throw new Error('Protected or unsupported sample extension');
    if (type === 'avc1') one(extra, 'avcC');
    if (type === 'mp4a') one(extra, 'esds');
    return type as 'avc1' | 'mp4a' | 'tx3g';
  }
  try {
    // Stop at the complete front moov; a partial mdat must never be treated as logical EOF.
    let at = 0;
    let moov: Box | undefined;
    while (at + 8 <= bytes.length && !moov) {
      let size = bytes.readUInt32BE(at);
      let header = 8;
      if (size === 1) {
        if (at + 16 > bytes.length) return undefined;
        const wide = bytes.readBigUInt64BE(at + 8);
        if (wide > BigInt(Number.MAX_SAFE_INTEGER)) return undefined;
        size = Number(wide);
        header = 16;
      }
      if (size < header || size > bytes.length - at || ++count > 4096) return undefined;
      const type = bytes.toString('latin1', at + 4, at + 8);
      if (at === 0) {
        if (
          type !== 'ftyp' ||
          size < header + 8 ||
          !['isom', 'iso2', 'mp41', 'mp42', 'avc1'].includes(
            bytes.toString('latin1', at + header, at + header + 4),
          )
        )
          return undefined;
      } else if (type === 'moov') moov = { type, start: at, data: at + header, end: at + size };
      else if (!['free', 'skip', 'wide'].includes(type)) return undefined;
      at += size;
    }
    if (!moov) return undefined;
    const tracks = children(moov, ['mvhd', 'trak', 'udta', 'meta', 'iods']).filter(
      (entry) => entry.type === 'trak',
    );
    if (tracks.length < 3 || tracks.length > 33) return undefined;
    let videoTracks = 0;
    let audioTracks = 0;
    let subtitleTracks = 0;
    let prefixCueCount: number | undefined;
    for (const track of tracks) {
      const mdia = one(children(track, ['tkhd', 'edts', 'mdia', 'udta']), 'mdia');
      const minf = one(children(mdia, ['mdhd', 'hdlr', 'minf']), 'minf');
      const media = children(minf, ['vmhd', 'smhd', 'nmhd', 'stbl', 'dinf']);
      references(one(media, 'dinf'));
      const samples = children(one(media, 'stbl'), [
        'stsd',
        'stts',
        'stsc',
        'stsz',
        'stco',
        'co64',
        'ctts',
        'stss',
        'sgpd',
        'sbgp',
      ]);
      for (const group of samples.filter((entry) => ['sgpd', 'sbgp'].includes(entry.type))) {
        if (
          group.end - group.data < 8 ||
          !['roll', 'prol', 'rap ', 'sync'].includes(
            bytes.toString('latin1', group.data + 4, group.data + 8),
          )
        )
          return undefined;
      }
      const codec = description(one(samples, 'stsd'));
      if (codec === 'avc1') videoTracks++;
      else if (codec === 'mp4a') audioTracks++;
      else {
        subtitleTracks++;
        if (partialFileSize !== undefined) {
          if (subtitleTracks !== 1 || samples.length !== 5) return undefined;
          prefixCueCount = countPrefixCues(
            bytes,
            at,
            partialFileSize,
            one(samples, 'stsz'),
            one(samples, 'stco'),
            one(samples, 'stsc'),
            one(samples, 'stts'),
          );
          if (!prefixCueCount) return undefined;
        }
      }
    }
    return videoTracks === 1 &&
      audioTracks >= 1 &&
      audioTracks <= 16 &&
      subtitleTracks >= 1 &&
      subtitleTracks <= 16
      ? { videoTracks, audioTracks, subtitleTracks, ...(prefixCueCount ? { prefixCueCount } : {}) }
      : undefined;
  } catch {
    // log: n/a — pure untrusted format admission returns unsupported; callers log the outcome.
    return undefined;
  }
}

// Only one plain tx3g sample per chunk. More complex layouts use the complete-file path.
function countPrefixCues(
  bytes: Buffer,
  at: number,
  fileSize: number,
  sizes: Box,
  offsets: Box,
  chunks: Box,
  times: Box,
): number {
  if (!Number.isSafeInteger(fileSize) || fileSize < bytes.length) return 0;
  if (bytes.toString('latin1', at + 4, at + 8) === 'free' && bytes.readUInt32BE(at) === 8) at += 8;
  if (
    bytes.toString('latin1', at + 4, at + 8) !== 'mdat' ||
    bytes.readUInt32BE(at) !== fileSize - at
  )
    return 0;
  const word = (box: Box, index: number) => bytes.readUInt32BE(box.data + 4 * index);
  const table = (box: Box, words: number) => box.end - box.data === 4 * words && word(box, 0) === 0;
  const count = word(sizes, 2);
  const runs = word(times, 1);
  if (
    !count ||
    count > 4096 ||
    !runs ||
    runs > count ||
    !table(sizes, 3 + count) ||
    word(sizes, 1) !== 0 ||
    !table(offsets, 2 + count) ||
    word(offsets, 1) !== count ||
    !table(chunks, 5) ||
    ![1, 2, 3, 4].every((i) => word(chunks, i) === 1) ||
    !table(times, 2 + 2 * runs)
  )
    return 0;
  let index = 0;
  let end = at + 8;
  let cues = 0;
  for (let run = 0; run < runs; run++) {
    const length = word(times, 2 + 2 * run);
    const duration = word(times, 3 + 2 * run);
    if (!length || index + length > count) return 0;
    for (let n = 0; n < length; n++, index++) {
      const offset = word(offsets, 2 + index);
      const size = word(sizes, 3 + index);
      if (offset < end || size < 2 || offset + size > fileSize) return 0;
      end = offset + size;
      // A zero-duration terminal length field has no room for dialogue.
      if (index === count - 1 && duration === 0 && size === 2 && offset >= bytes.length) continue;
      if (end > bytes.length || bytes.readUInt16BE(offset) !== size - 2) return 0;
      if (size > 2) {
        if (!duration) return 0;
        cues++;
      }
    }
  }
  return index === count ? cues : 0;
}
