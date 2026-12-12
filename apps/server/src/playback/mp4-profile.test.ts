import { expect, it } from 'vitest';
import { clearMp4Profile } from './mp4-profile.js';

export function box(type: string, ...parts: Buffer[]): Buffer {
  const body = Buffer.concat(parts);
  const header = Buffer.alloc(8);
  header.writeUInt32BE(body.length + 8);
  header.write(type, 4, 'latin1');
  return Buffer.concat([header, body]);
}
function word(value: number): Buffer {
  const result = Buffer.alloc(4);
  result.writeUInt32BE(value);
  return result;
}
export function clearFixture(): Buffer {
  const track = (type: string, fixed: number, extra: Buffer) => {
    const entry = Buffer.alloc(fixed);
    entry.writeUInt16BE(1, 6);
    const stsd = box('stsd', word(0), word(1), box(type, entry, extra));
    const dref = box('dref', word(0), word(1), box('url ', word(1)));
    return box('trak', box('mdia', box('minf', box('dinf', dref), box('stbl', stsd))));
  };
  return Buffer.concat([
    box('ftyp', Buffer.from('isom0000')),
    box(
      'moov',
      track('avc1', 78, box('avcC', Buffer.from('configuration'))),
      track('mp4a', 28, box('esds', Buffer.from('configuration'))),
      track('tx3g', 38, box('ftab', Buffer.alloc(2))),
    ),
    box('mdat', Buffer.from('verified synthetic sample data')),
  ]);
}
it('accepts only the bounded clear non-fragmented first profile', () => {
  expect(clearMp4Profile(clearFixture())).toEqual({
    videoTracks: 1,
    audioTracks: 1,
    subtitleTracks: 1,
  });
});
it.each(['encv', 'enca', 'enct', 'sinf', 'mvex', 'seig'])(
  'refuses protected or unsupported %s descriptions',
  (kind) => {
    const bytes = clearFixture();
    const from =
      kind === 'encv'
        ? 'avc1'
        : kind === 'enca'
          ? 'mp4a'
          : kind === 'enct'
            ? 'tx3g'
            : kind === 'sinf'
              ? 'esds'
              : kind === 'mvex'
                ? 'trak'
                : 'ftab';
    bytes.write(kind, bytes.indexOf(from), 'latin1');
    expect(clearMp4Profile(bytes)).toBeUndefined();
  },
);
it('refuses truncation, ambiguous lengths, external data references and oversized input', () => {
  const bytes = clearFixture();
  for (const cut of [0, 7, 16, bytes.indexOf('moov') + 12])
    expect(clearMp4Profile(bytes.subarray(0, cut))).toBeUndefined();
  const external = Buffer.from(bytes);
  external.writeUInt32BE(0, external.indexOf('url ') + 4);
  expect(clearMp4Profile(external)).toBeUndefined();
  const bad = Buffer.from(bytes);
  bad.writeUInt32BE(0, bad.indexOf('stsd') - 4);
  expect(clearMp4Profile(bad)).toBeUndefined();
  expect(clearMp4Profile(Buffer.alloc(8 * 1024 * 1024 + 1))).toBeUndefined();
});
