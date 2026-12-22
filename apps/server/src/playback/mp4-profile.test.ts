import { describe, expect, it } from 'vitest';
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
export function clearFixture(tables: Buffer[] = []): Buffer {
  const track = (type: string, fixed: number, extra: Buffer) => {
    const entry = Buffer.alloc(fixed);
    entry.writeUInt16BE(1, 6);
    const stsd = box('stsd', word(0), word(1), box(type, entry, extra));
    const dref = box('dref', word(0), word(1), box('url ', word(1)));
    return box(
      'trak',
      box(
        'mdia',
        box('minf', box('dinf', dref), box('stbl', stsd, ...(type === 'tx3g' ? tables : []))),
      ),
    );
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

it('requires all timed dialogue and consistent chunk, size and timing tables before EOF', () => {
  const fixture = (start: number) =>
    clearFixture([
      box('stsz', ...[0, 0, 2, 4, 2].map(word)),
      box('stco', ...[0, 2, start, start + 20].map(word)),
      box('stsc', ...[0, 1, 1, 1, 1].map(word)),
      box('stts', ...[0, 2, 1, 10, 1, 0].map(word)),
    ]);
  const start = fixture(0).indexOf('mdat') + 4;
  const file = fixture(start);
  file.writeUInt16BE(2, start);
  const prefix = file.subarray(0, start + 4);
  expect(clearMp4Profile(prefix, file.length)?.prefixCueCount).toBe(1);
  expect(clearMp4Profile(prefix.subarray(0, -1), file.length)).toBeUndefined();
  expect(clearMp4Profile(prefix, file.length + 1)).toBeUndefined();
  for (const [name, index, value] of [
    ['stsz', 4, 4],
    ['stco', 2, start - 1],
    ['stsc', 3, 2],
    ['stts', 5, 1],
    ['stts', 2, 2],
  ] as const) {
    const changed = Buffer.from(prefix);
    changed.writeUInt32BE(value, changed.indexOf(name) + 4 + 4 * index);
    expect(clearMp4Profile(changed, file.length)).toBeUndefined();
  }
});

// --- Hand-built boxes for the structural refusals -------------------------------------------

type Codec = 'avc1' | 'mp4a' | 'tx3g';
const FIXED = { avc1: 78, mp4a: 28, tx3g: 38 } as const;
const REQUIRED = { avc1: 'avcC', mp4a: 'esds', tx3g: 'ftab' } as const;

interface TrackOptions {
  readonly tables?: readonly Buffer[];
  readonly extra?: Buffer;
  readonly entryIndex?: number;
  readonly audioVersion?: number;
  readonly dinf?: Buffer;
  readonly stsd?: Buffer;
}

function dref(...refs: Buffer[]): Buffer {
  return box('dref', word(0), word(refs.length), ...refs);
}
function trak(codec: Codec, options: TrackOptions = {}): Buffer {
  const entry = Buffer.alloc(FIXED[codec]);
  entry.writeUInt16BE(options.entryIndex ?? 1, 6);
  if (codec === 'mp4a') entry.writeUInt16BE(options.audioVersion ?? 0, 8);
  const extra = options.extra ?? box(REQUIRED[codec], Buffer.from('configuration'));
  const stsd = options.stsd ?? box('stsd', word(0), word(1), box(codec, entry, extra));
  const dinf = options.dinf ?? box('dinf', dref(box('url ', word(1))));
  return box('trak', box('mdia', box('minf', dinf, box('stbl', stsd, ...(options.tables ?? [])))));
}
const VIDEO = (): Buffer => trak('avc1');
const AUDIO = (): Buffer => trak('mp4a');
const TEXT = (): Buffer => trak('tx3g');
const FTYP = (brand = 'isom'): Buffer => box('ftyp', Buffer.from(`${brand}0000`));
const MDAT = (): Buffer => box('mdat', Buffer.from('verified synthetic sample data'));
function file(tracks: readonly Buffer[], ...head: Buffer[]): Buffer {
  return Buffer.concat([...(head.length ? head : [FTYP()]), box('moov', ...tracks), MDAT()]);
}
const wide = (type: string, body: Buffer): Buffer => {
  const header = Buffer.alloc(16);
  header.writeUInt32BE(1);
  header.write(type, 4, 'latin1');
  header.writeBigUInt64BE(BigInt(16 + body.length), 8);
  return Buffer.concat([header, body]);
};

describe('clearMp4Profile admission', () => {
  it('accepts several audio and subtitle tracks up to the limit of 16', () => {
    const tracks = [
      VIDEO(),
      ...Array.from({ length: 16 }, AUDIO),
      ...Array.from({ length: 16 }, TEXT),
    ];
    expect(clearMp4Profile(file(tracks))).toEqual({
      videoTracks: 1,
      audioTracks: 16,
      subtitleTracks: 16,
    });
  });

  it.each([
    ['17 audio tracks', [VIDEO(), ...Array.from({ length: 17 }, AUDIO), TEXT()]],
    ['17 subtitle tracks', [VIDEO(), AUDIO(), ...Array.from({ length: 17 }, TEXT)]],
    ['no video', [AUDIO(), AUDIO(), TEXT()]],
    ['two video tracks', [VIDEO(), VIDEO(), AUDIO(), TEXT()]],
    ['no audio', [VIDEO(), TEXT(), TEXT()]],
    ['no subtitle', [VIDEO(), AUDIO(), AUDIO()]],
    ['fewer than three tracks', [VIDEO(), AUDIO()]],
    ['more than 33 tracks', [VIDEO(), ...Array.from({ length: 33 }, AUDIO)]],
  ])('refuses %s', (_name, tracks) => {
    expect(clearMp4Profile(file(tracks))).toBeUndefined();
  });

  it('accepts the 33-track maximum', () => {
    const tracks = [
      VIDEO(),
      ...Array.from({ length: 16 }, AUDIO),
      ...Array.from({ length: 16 }, TEXT),
    ];
    expect(tracks).toHaveLength(33);
    expect(clearMp4Profile(file(tracks))).toMatchObject({ videoTracks: 1 });
  });

  it.each(['isom', 'iso2', 'mp41', 'mp42', 'avc1'])('accepts the %s brand', (brand) => {
    expect(clearMp4Profile(file([VIDEO(), AUDIO(), TEXT()], FTYP(brand)))).toBeDefined();
  });

  it('accepts free, skip and wide boxes between ftyp and moov', () => {
    const padding = [box('free', Buffer.alloc(3)), box('skip'), box('wide')];
    expect(clearMp4Profile(file([VIDEO(), AUDIO(), TEXT()], FTYP(), ...padding))).toBeDefined();
  });

  it('accepts a wide-size moov and wide-size children', () => {
    const body = Buffer.concat([VIDEO(), AUDIO(), TEXT()]);
    const bytes = Buffer.concat([FTYP(), wide('moov', body), MDAT()]);
    expect(clearMp4Profile(bytes)).toBeDefined();
    const wideTrack = wide('trak', VIDEO().subarray(8));
    expect(clearMp4Profile(file([wideTrack, AUDIO(), TEXT()]))).toBeDefined();
  });

  it.each([
    ['a first box that is not ftyp', Buffer.concat([box('moov', VIDEO(), AUDIO(), TEXT())])],
    ['an unknown brand', file([VIDEO(), AUDIO(), TEXT()], FTYP('qt  '))],
    [
      'a ftyp too short for a brand',
      file([VIDEO(), AUDIO(), TEXT()], box('ftyp', Buffer.alloc(4))),
    ],
    ['an unknown top-level box before moov', file([VIDEO(), AUDIO(), TEXT()], FTYP(), box('mdat'))],
    ['a fragmented moof before moov', file([VIDEO(), AUDIO(), TEXT()], FTYP(), box('moof'))],
    ['no moov at all', Buffer.concat([FTYP(), MDAT()])],
    ['a box larger than the input', file([VIDEO(), AUDIO(), TEXT()]).subarray(0, -40)],
    ['an empty input', Buffer.alloc(0)],
  ])('refuses %s', (_name, bytes) => {
    expect(clearMp4Profile(bytes)).toBeUndefined();
  });

  it('refuses a top-level wide box that is truncated, absurd or smaller than its header', () => {
    const truncated = Buffer.concat([
      FTYP(),
      Buffer.from([0, 0, 0, 1, 0x6d, 0x6f, 0x6f, 0x76, 0, 0]),
    ]);
    expect(clearMp4Profile(truncated)).toBeUndefined();
    const absurd = Buffer.concat([FTYP(), wide('moov', Buffer.alloc(0))]);
    absurd.writeBigUInt64BE(BigInt(Number.MAX_SAFE_INTEGER) + 1n, absurd.length - 8);
    expect(clearMp4Profile(absurd)).toBeUndefined();
    const small = Buffer.concat([FTYP(), wide('moov', Buffer.alloc(0))]);
    small.writeBigUInt64BE(4n, small.length - 8);
    expect(clearMp4Profile(small)).toBeUndefined();
  });

  it('refuses a top-level box that exceeds the 4096-box budget', () => {
    const many = Array.from({ length: 4100 }, () => box('free'));
    expect(clearMp4Profile(file([VIDEO(), AUDIO(), TEXT()], FTYP(), ...many))).toBeUndefined();
  });

  it.each([
    ['a box size smaller than its header', (b: Buffer, at: number) => b.writeUInt32BE(4, at)],
    ['a box overrunning its parent', (b: Buffer, at: number) => b.writeUInt32BE(9999, at)],
  ])('refuses a nested trak with %s', (_name, corrupt) => {
    const bytes = file([VIDEO(), AUDIO(), TEXT()]);
    corrupt(bytes, bytes.indexOf('trak') - 4);
    expect(clearMp4Profile(bytes)).toBeUndefined();
  });

  it('refuses a wide child box that is truncated or absurd', () => {
    const body = (size: bigint): Buffer => {
      const child = wide('trak', Buffer.alloc(0));
      child.writeBigUInt64BE(size, 8);
      return child;
    };
    const mk = (child: Buffer) =>
      Buffer.concat([FTYP(), box('moov', VIDEO(), AUDIO(), TEXT(), child), MDAT()]);
    expect(clearMp4Profile(mk(body(BigInt(Number.MAX_SAFE_INTEGER) + 1n)))).toBeUndefined();
    // A 12-byte tail inside moov cannot hold the 16-byte wide header.
    const short = Buffer.from([0, 0, 0, 1, 0x74, 0x72, 0x61, 0x6b, 0, 0, 0, 0]);
    expect(clearMp4Profile(mk(short))).toBeUndefined();
  });

  it('refuses trailing bytes inside moov that cannot form a box header', () => {
    const bytes = Buffer.concat([
      FTYP(),
      box('moov', VIDEO(), AUDIO(), TEXT(), Buffer.from([1, 2, 3])),
      MDAT(),
    ]);
    expect(clearMp4Profile(bytes)).toBeUndefined();
  });

  it('refuses a moov child outside the whitelist, e.g. mvex or a nested moof', () => {
    expect(clearMp4Profile(file([VIDEO(), AUDIO(), TEXT(), box('mvex')]))).toBeUndefined();
  });

  it.each(['mvhd', 'udta', 'meta', 'iods'])('tolerates a %s box inside moov', (kind) => {
    expect(clearMp4Profile(file([box(kind), VIDEO(), AUDIO(), TEXT()]))).toBeDefined();
  });
});

describe('clearMp4Profile track structure', () => {
  const withTrack = (bad: Buffer) => file([bad, VIDEO(), AUDIO(), TEXT()]);

  it('refuses a track without mdia or with two of them', () => {
    expect(clearMp4Profile(withTrack(box('trak', box('tkhd'))))).toBeUndefined();
    const mdia = VIDEO().subarray(8);
    expect(clearMp4Profile(withTrack(box('trak', mdia, mdia)))).toBeUndefined();
  });

  it('refuses a track child outside the whitelist', () => {
    expect(
      clearMp4Profile(withTrack(box('trak', box('tref'), VIDEO().subarray(8)))),
    ).toBeUndefined();
  });

  it('refuses media information with an unknown child', () => {
    const bad = box(
      'trak',
      box('mdia', box('minf', box('dinf', dref(box('url ', word(1)))), box('stbl'), box('xxxx'))),
    );
    expect(clearMp4Profile(withTrack(bad))).toBeUndefined();
  });

  it('refuses a sample table with an unknown or protection child', () => {
    for (const child of ['sinf', 'senc', 'saio'])
      expect(clearMp4Profile(withTrack(trak('avc1', { tables: [box(child)] })))).toBeUndefined();
  });

  it('accepts the optional sample tables of the whitelist', () => {
    const tables = ['stts', 'stsc', 'stsz', 'stco', 'co64', 'ctts', 'stss'].map((t) => box(t));
    expect(clearMp4Profile(file([trak('avc1', { tables }), AUDIO(), TEXT()]))).toBeDefined();
  });

  it('refuses a missing or duplicated stsd, dinf or stbl', () => {
    const noStsd = box(
      'trak',
      box('mdia', box('minf', box('dinf', dref(box('url ', word(1)))), box('stbl'))),
    );
    expect(clearMp4Profile(withTrack(noStsd))).toBeUndefined();
    const stsd = trak('avc1').subarray(8);
    expect(clearMp4Profile(withTrack(trak('avc1', { tables: [box('stsd')] })))).toBeUndefined();
    const noDinf = box('trak', box('mdia', box('minf', box('stbl'))));
    expect(clearMp4Profile(withTrack(noDinf))).toBeUndefined();
    expect(stsd.length).toBeGreaterThan(0);
  });

  describe('data references', () => {
    it.each([
      ['a non-zero dref version', dref(box('url ', word(1))).fill(1, 8, 9)],
      ['a dref without an entry count', box('dref', Buffer.alloc(4))],
      ['two entries counted', box('dref', word(0), word(2), box('url ', word(1)))],
      ['no entry at all', dref()],
      [
        'two entries present',
        box('dref', word(0), word(1), box('url ', word(1)), box('url ', word(1))),
      ],
      ['an urn entry', dref(box('urn ', word(1)))],
      ['a url entry with a location string', dref(box('url ', word(1), Buffer.from('http://x\0')))],
      ['a url entry that is not self-contained', dref(box('url ', word(0)))],
    ])('refuses %s', (_name, reference) => {
      const dinf = box('dinf', reference);
      expect(clearMp4Profile(withTrack(trak('avc1', { dinf })))).toBeUndefined();
    });

    it('refuses a dinf holding anything other than one dref', () => {
      const dinf = box('dinf', dref(box('url ', word(1))), box('free'));
      expect(clearMp4Profile(withTrack(trak('avc1', { dinf })))).toBeUndefined();
    });
  });

  describe('sample descriptions', () => {
    const entry = (codec: Codec, index = 1) => {
      const body = Buffer.alloc(FIXED[codec]);
      body.writeUInt16BE(index, 6);
      return body;
    };
    it.each([
      [
        'a non-zero stsd version',
        box('stsd', word(1), word(1), box('avc1', entry('avc1'), box('avcC'))),
        'avc1',
      ],
      ['an stsd without entries', box('stsd', word(0), word(0)), 'avc1'],
      [
        'two entries counted',
        box('stsd', word(0), word(2), box('avc1', entry('avc1'), box('avcC'))),
        'avc1',
      ],
      ['a truncated stsd', box('stsd', Buffer.alloc(4)), 'avc1'],
      [
        'two sample entries present',
        box(
          'stsd',
          word(0),
          word(1),
          box('avc1', entry('avc1'), box('avcC')),
          box('avc1', entry('avc1'), box('avcC')),
        ),
        'avc1',
      ],
      [
        'a data reference index other than 1',
        box('stsd', word(0), word(1), box('avc1', entry('avc1', 2), box('avcC'))),
        'avc1',
      ],
      [
        'an entry too short for the fixed fields',
        box('stsd', word(0), word(1), box('avc1', Buffer.alloc(40))),
        'avc1',
      ],
      ['a tiny entry without data', box('stsd', word(0), word(1), box('avc1')), 'avc1'],
      [
        'an unknown codec',
        box('stsd', word(0), word(1), box('hvc1', entry('avc1'), box('hvcC'))),
        'avc1',
      ],
    ])('refuses %s', (_name, stsd) => {
      expect(clearMp4Profile(file([trak('avc1', { stsd }), AUDIO(), TEXT()]))).toBeUndefined();
    });

    it('refuses an audio entry with a non-zero sound version', () => {
      expect(
        clearMp4Profile(file([VIDEO(), trak('mp4a', { audioVersion: 1 }), TEXT()])),
      ).toBeUndefined();
    });

    it.each([
      ['a video entry without avcC', trak('avc1', { extra: box('btrt') })],
      [
        'a video entry with two avcC',
        trak('avc1', { extra: Buffer.concat([box('avcC'), box('avcC')]) }),
      ],
      [
        'a video entry with a protection box',
        trak('avc1', { extra: Buffer.concat([box('avcC'), box('sinf')]) }),
      ],
    ])('refuses %s', (_name, track) => {
      expect(clearMp4Profile(file([track, AUDIO(), TEXT()]))).toBeUndefined();
    });

    it.each([
      ['an audio entry without esds', trak('mp4a', { extra: box('btrt') })],
      [
        'an audio entry with a protection box',
        trak('mp4a', { extra: Buffer.concat([box('esds'), box('sinf')]) }),
      ],
    ])('refuses %s', (_name, track) => {
      expect(clearMp4Profile(file([VIDEO(), track, TEXT()]))).toBeUndefined();
    });

    it('accepts the optional boxes each codec allows', () => {
      const avc = trak('avc1', {
        extra: Buffer.concat(['avcC', 'btrt', 'pasp', 'colr', 'clap', 'fiel'].map((t) => box(t))),
      });
      const aac = trak('mp4a', { extra: Buffer.concat([box('esds'), box('btrt')]) });
      const text = trak('tx3g', { extra: Buffer.concat([box('ftab'), box('btrt')]) });
      expect(clearMp4Profile(file([avc, aac, text]))).toBeDefined();
    });
  });

  describe('sample groups', () => {
    const group = (kind: 'sgpd' | 'sbgp', type: string) =>
      box(kind, word(0), Buffer.from(type, 'latin1'));
    it.each(['roll', 'prol', 'rap ', 'sync'])('accepts the %s grouping', (type) => {
      const track = trak('avc1', { tables: [group('sgpd', type), group('sbgp', type)] });
      expect(clearMp4Profile(file([track, AUDIO(), TEXT()]))).toBeDefined();
    });

    it.each([
      ['an unknown grouping type', group('sgpd', 'seig')],
      ['an encryption grouping on sbgp', group('sbgp', 'seig')],
      ['a group box too short to name its type', box('sgpd', word(0))],
    ])('refuses %s', (_name, table) => {
      const track = trak('avc1', { tables: [table] });
      expect(clearMp4Profile(file([track, AUDIO(), TEXT()]))).toBeUndefined();
    });
  });
});

describe('clearMp4Profile partial prefix', () => {
  const tables = (...rest: Buffer[]) => rest;
  const stsz = (...v: number[]) => box('stsz', ...v.map(word));
  const stco = (...v: number[]) => box('stco', ...v.map(word));
  const stsc = (...v: number[]) => box('stsc', ...v.map(word));
  const stts = (...v: number[]) => box('stts', ...v.map(word));

  /** moov + mdat with tables built from the (stable-size) mdat data offset. */
  function cueFile(
    make: (start: number) => Buffer[],
    mdatBody: Buffer = Buffer.alloc(40),
    before: Buffer[] = [],
  ) {
    const build = (start: number) =>
      Buffer.concat([
        FTYP(),
        box('moov', VIDEO(), AUDIO(), trak('tx3g', { tables: make(start) })),
        ...before,
        box('mdat', mdatBody),
      ]);
    const start = build(0).indexOf('mdat') + 4;
    const bytes = build(start);
    return { bytes, start };
  }
  const valid = (start: number) =>
    tables(
      stsz(0, 0, 2, 4, 2),
      stco(0, 2, start, start + 20),
      stsc(0, 1, 1, 1, 1),
      stts(0, 2, 1, 10, 1, 0),
    );
  function body(...cues: Array<{ at: number; text: string }>): Buffer {
    const result: Buffer = Buffer.alloc(40);
    for (const cue of cues) {
      result.writeUInt16BE(cue.text.length, cue.at);
      result.write(cue.text, cue.at + 2, 'latin1');
    }
    return result;
  }

  it('counts the cues of a readable prefix and tolerates the unread zero-length terminal sample', () => {
    const { bytes, start } = cueFile(valid, body({ at: 0, text: 'hi' }));
    expect(clearMp4Profile(bytes.subarray(0, start + 4), bytes.length)).toMatchObject({
      prefixCueCount: 1,
    });
  });

  it('counts the terminal sample once it lies inside the prefix and is a bare length', () => {
    const { bytes, start } = cueFile(valid, body({ at: 0, text: 'hi' }));
    expect(clearMp4Profile(bytes.subarray(0, start + 22), bytes.length)).toMatchObject({
      prefixCueCount: 1,
    });
  });

  it('skips an 8-byte free box before mdat', () => {
    const { bytes, start } = cueFile((s) => valid(s + 8), body({ at: 0, text: 'hi' }), []);
    // Insert a free box between moov and mdat and shift the offsets accordingly.
    const moovEnd = bytes.indexOf('mdat') - 4;
    const withFree = Buffer.concat([
      bytes.subarray(0, moovEnd),
      box('free'),
      bytes.subarray(moovEnd),
    ]);
    expect(
      clearMp4Profile(withFree.subarray(0, start + 8 + 4), withFree.length)?.prefixCueCount,
    ).toBe(1);
  });

  it('refuses a free box that is not exactly 8 bytes before mdat', () => {
    const { bytes, start } = cueFile((s) => valid(s + 12), body({ at: 0, text: 'hi' }));
    const moovEnd = bytes.indexOf('mdat') - 4;
    const withFree = Buffer.concat([
      bytes.subarray(0, moovEnd),
      box('free', Buffer.alloc(4)),
      bytes.subarray(moovEnd),
    ]);
    expect(clearMp4Profile(withFree.subarray(0, start + 16), withFree.length)).toBeUndefined();
  });

  it.each([
    ['a file size that is not an integer', 1.5],
    ['a file size smaller than the prefix', 10],
    ['a negative file size', -1],
    ['an infinite file size', Number.POSITIVE_INFINITY],
  ])('refuses %s', (_name, size) => {
    const { bytes, start } = cueFile(valid, body({ at: 0, text: 'hi' }));
    expect(clearMp4Profile(bytes.subarray(0, start + 4), size)).toBeUndefined();
  });

  it('refuses a prefix whose data box is not mdat or whose size disagrees with the file', () => {
    const { bytes, start } = cueFile(valid, body({ at: 0, text: 'hi' }));
    const renamed = Buffer.from(bytes);
    renamed.write('wide', start - 4, 'latin1');
    expect(clearMp4Profile(renamed.subarray(0, start + 4), bytes.length)).toBeUndefined();
    expect(clearMp4Profile(bytes.subarray(0, start + 4), bytes.length - 1)).toBeUndefined();
  });

  it('refuses a second subtitle track or a subtitle table set that is not exactly five boxes', () => {
    const { bytes, start } = cueFile(valid, body({ at: 0, text: 'hi' }));
    const second = Buffer.concat([
      FTYP(),
      box(
        'moov',
        VIDEO(),
        AUDIO(),
        trak('tx3g', { tables: valid(0) }),
        trak('tx3g', { tables: valid(0) }),
      ),
      box('mdat', Buffer.alloc(40)),
    ]);
    expect(clearMp4Profile(second.subarray(0, 300), second.length)).toBeUndefined();
    const four = cueFile((s) => valid(s).slice(0, 3), body({ at: 0, text: 'hi' }));
    expect(
      clearMp4Profile(four.bytes.subarray(0, four.start + 4), four.bytes.length),
    ).toBeUndefined();
    expect(clearMp4Profile(bytes.subarray(0, start + 4), bytes.length)).toBeDefined();
  });

  it('does not require sample tables when the whole file is available', () => {
    expect(clearMp4Profile(clearFixture())).toEqual({
      videoTracks: 1,
      audioTracks: 1,
      subtitleTracks: 1,
    });
  });

  it.each([
    ['no sample at all', () => [stsz(0, 0, 0), stco(0, 0), stsc(0, 1, 1, 1, 1), stts(0, 0)]],
    [
      'zero time-to-sample runs',
      (s: number) => [stsz(0, 0, 2, 4, 2), stco(0, 2, s, s + 20), stsc(0, 1, 1, 1, 1), stts(0, 0)],
    ],
    [
      'more runs than samples',
      (s: number) => [
        stsz(0, 0, 2, 4, 2),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 3, 1, 10, 1, 10, 1, 10),
      ],
    ],
    [
      'a run of zero samples',
      (s: number) => [
        stsz(0, 0, 2, 4, 2),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 0, 10, 2, 0),
      ],
    ],
    [
      'a run longer than the sample count',
      (s: number) => [
        stsz(0, 0, 2, 4, 2),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 1, 3, 10),
      ],
    ],
    [
      'runs that do not cover every sample',
      (s: number) => [
        stsz(0, 0, 2, 4, 2),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 1, 1, 10),
      ],
    ],
    [
      'a sample size field that is not zero',
      (s: number) => [
        stsz(0, 7, 2, 4, 2),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 10, 1, 0),
      ],
    ],
    [
      'a chunk offset count that disagrees',
      (s: number) => [
        stsz(0, 0, 2, 4, 2),
        stco(0, 1, s),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 10, 1, 0),
      ],
    ],
    [
      'a sample smaller than its own length field',
      (s: number) => [
        stsz(0, 0, 2, 1, 2),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 10, 1, 0),
      ],
    ],
    [
      'a sample running past the end of the file',
      (s: number) => [
        stsz(0, 0, 2, 4, 200),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 10, 1, 0),
      ],
    ],
    [
      'overlapping samples',
      (s: number) => [
        stsz(0, 0, 2, 4, 2),
        stco(0, 2, s, s + 2),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 10, 1, 0),
      ],
    ],
    [
      'a dialogue sample with no duration',
      (s: number) => [
        stsz(0, 0, 2, 4, 2),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 0, 1, 0),
      ],
    ],
    [
      'a table with a non-zero version',
      (s: number) => [
        stsz(1, 0, 2, 4, 2),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 10, 1, 0),
      ],
    ],
    [
      'only empty cues',
      (s: number) => [
        stsz(0, 0, 2, 2, 2),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 10, 1, 0),
      ],
    ],
  ])('refuses %s', (_name, make) => {
    const { bytes, start } = cueFile(make, body({ at: 0, text: 'hi' }));
    expect(clearMp4Profile(bytes.subarray(0, start + 4), bytes.length)).toBeUndefined();
  });

  it('refuses a cue whose length prefix disagrees with its sample size', () => {
    const { bytes, start } = cueFile(valid, body({ at: 0, text: 'hello' }));
    bytes.writeUInt16BE(1, start);
    expect(clearMp4Profile(bytes.subarray(0, start + 4), bytes.length)).toBeUndefined();
  });

  it('refuses a non-terminal sample that lies beyond the prefix', () => {
    const { bytes, start } = cueFile(
      (s) => [
        stsz(0, 0, 2, 4, 4),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 10, 1, 10),
      ],
      body({ at: 0, text: 'hi' }),
    );
    expect(clearMp4Profile(bytes.subarray(0, start + 4), bytes.length)).toBeUndefined();
  });

  it('refuses a terminal zero-duration length that is not a bare 2-byte field once readable', () => {
    const { bytes, start } = cueFile(
      (s) => [
        stsz(0, 0, 2, 4, 4),
        stco(0, 2, s, s + 20),
        stsc(0, 1, 1, 1, 1),
        stts(0, 2, 1, 10, 1, 0),
      ],
      body({ at: 0, text: 'hi' }),
    );
    expect(clearMp4Profile(bytes.subarray(0, start + 4), bytes.length)).toBeUndefined();
  });
});
