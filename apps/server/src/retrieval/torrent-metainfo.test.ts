import { createHash } from 'node:crypto';
import { expect, it } from 'vitest';
import {
  selectArchiveMovie,
  admitTorrentMetainfo,
  MAX_TORRENT_METAINFO_BYTES,
} from './torrent-metainfo.js';
import {
  createVerifiedPreparationReader,
  fingerprintPreparationLayout,
  MAX_PREPARATION_PIECES,
} from './verified-ranges.js';

const approved = 'https://tracker.example/announce';
const alternative = 'udp://tracker.example:6969/announce';
type FixtureValue = string | Buffer | number | FixtureValue[] | { [key: string]: FixtureValue };

function encode(value: FixtureValue): Buffer {
  if (typeof value === 'number') return Buffer.from(`i${value}e`);
  if (typeof value === 'string') return encode(Buffer.from(value));
  if (Buffer.isBuffer(value)) return Buffer.concat([Buffer.from(`${value.length}:`), value]);
  if (Array.isArray(value))
    return Buffer.concat([Buffer.from('l'), ...value.map(encode), Buffer.from('e')]);
  return Buffer.concat([
    Buffer.from('d'),
    ...Object.entries(value)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .flatMap(([key, item]) => [encode(key), encode(item)]),
    Buffer.from('e'),
  ]);
}

const hashes = ['abcd', 'efgh', 'ij'].map((part) => createHash('sha1').update(part).digest());
function fixture(
  infoChange: Record<string, FixtureValue> = {},
  outer: Record<string, FixtureValue> = {},
) {
  const info = encode({
    length: 10,
    name: 'movie.mp4',
    'piece length': 4,
    pieces: Buffer.concat(hashes),
    ...infoChange,
  });
  const reference = createHash('sha1').update(info).digest('hex');
  const raw = envelope(info, outer);
  return { info, reference, raw, expected: { reference, expectedBytes: 10 } };
}

function envelope(info: Buffer, outer: Record<string, FixtureValue> = {}): Buffer {
  // info sorts after these fixture fields; arbitrary extra root fields use the encoder below.
  const prefix = encode({ announce: approved, ...outer });
  return Buffer.concat([prefix.subarray(0, -1), encode('info'), info, Buffer.from('e')]);
}

it('admits exact v1 identity and piece geometry without treating it as media conformity', () => {
  const h = fixture();
  const result = admitTorrentMetainfo(h.raw, h.expected, [approved]);
  expect(result.state).toBe('admitted');
  if (result.state !== 'admitted') throw new Error('Expected admitted fixture');
  const layout = {
    fileSize: 10,
    pieceSize: 4,
    pieceHashes: hashes.map((hash) => hash.toString('hex')),
  };
  expect(result.artifact).toMatchObject({
    reference: h.reference,
    sourceName: 'movie.mp4',
    layout,
    layoutFingerprint: fingerprintPreparationLayout(layout),
    trackerCount: 1,
  });
  const outbound = Buffer.from(result.artifact.copyMetainfo());
  expect(outbound).toEqual(envelope(h.info, { 'announce-list': [[approved]] }));
  expect(Object.isFrozen(result.artifact.layout.pieceHashes)).toBe(true);
});

it('retains the original info bytes but drops web seeds, bootstrap peers and unapproved trackers', () => {
  const h = fixture({ private: 1, source: 'fixture' });
  const raw = encode({
    announce: 'http://unapproved.example/announce',
    'announce-list': [
      ['http://unapproved.example/announce', alternative],
      [approved, alternative],
    ],
    'url-list': ['https://unapproved.example/movie.mp4'],
    httpseeds: ['http://unapproved.example/seed'],
    nodes: [['unapproved.example', 6881]],
    info: {
      length: 10,
      name: 'movie.mp4',
      'piece length': 4,
      pieces: Buffer.concat(hashes),
      private: 1,
      source: 'fixture',
    },
  });
  const result = admitTorrentMetainfo(raw, h.expected, [approved, alternative]);
  if (result.state !== 'admitted') throw new Error('Expected admitted fixture');
  expect(Buffer.from(result.artifact.copyMetainfo())).toEqual(
    envelope(h.info, { announce: alternative, 'announce-list': [[alternative, approved]] }),
  );
  expect(result.artifact.trackerCount).toBe(2);
});

it('keeps retained bytes independent of input and every outbound copy', () => {
  const h = fixture();
  const result = admitTorrentMetainfo(h.raw, h.expected, [approved]);
  if (result.state !== 'admitted') throw new Error('Expected admitted fixture');
  const expected = result.artifact.copyMetainfo();
  h.raw.fill(0);
  result.artifact.copyMetainfo().fill(0);
  expect(result.artifact.copyMetainfo()).toEqual(expected);
  expect(admitTorrentMetainfo(expected, h.expected, [approved]).state).toBe('admitted');
});

const unsupportedInfo: Record<string, FixtureValue>[] = [
  { files: [{ length: 10, path: ['movie.mp4'] }] },
  { 'meta version': 2 },
  { 'file tree': {} },
  { 'symlink path': ['other'] },
  { attr: 'l' },
  { 'name.utf-8': 'different.mp4' },
  { unknown: 'extension' },
  { private: 2 },
  { private: '1' },
];
it.each(unsupportedInfo)('refuses unsupported or ambiguous info semantics (case %#)', (change) => {
  const h = fixture(change);
  expect(admitTorrentMetainfo(h.raw, h.expected, [approved])).toEqual({
    state: 'refused',
    reason: 'unsupported',
  });
});

it.each([
  '',
  '.',
  '..',
  '../movie.mp4',
  '/movie.mp4',
  'a\\b.mp4',
  'x:movie.mp4',
  'x\n.mp4',
  'x'.repeat(256),
])('refuses a basename that cannot describe one safe source file (case %#)', (name) => {
  const h = fixture({ name });
  expect(admitTorrentMetainfo(h.raw, h.expected, [approved])).toEqual({
    state: 'refused',
    reason: 'unsupported',
  });
});

it('rejects invalid UTF-8 rather than accepting replacement characters', () => {
  const h = fixture({ name: Buffer.from([0xc3, 0x28]) });
  expect(admitTorrentMetainfo(h.raw, h.expected, [approved])).toEqual({
    state: 'refused',
    reason: 'unsupported',
  });
});

it('refuses mismatched selected identity and logical length', () => {
  const h = fixture();
  for (const expected of [
    { ...h.expected, reference: '0'.repeat(40) },
    { ...h.expected, expectedBytes: 11 },
  ]) {
    expect(admitTorrentMetainfo(h.raw, expected, [approved])).toEqual({
      state: 'refused',
      reason: 'mismatch',
    });
  }
});

const unsupportedGeometry: Record<string, FixtureValue>[] = [
  { pieces: Buffer.alloc(0) },
  { pieces: Buffer.alloc(21) },
  { pieces: Buffer.alloc(40) },
  { pieces: Buffer.alloc((MAX_PREPARATION_PIECES + 1) * 20) },
  { 'piece length': 0 },
  { 'piece length': -1 },
  { 'piece length': 4 * 1024 * 1024 + 1 },
];
it.each(unsupportedGeometry)(
  'refuses unsupported or inconsistent piece geometry (case %#)',
  (change) => {
    const h = fixture(change);
    expect(admitTorrentMetainfo(h.raw, h.expected, [approved])).toEqual({
      state: 'refused',
      reason: 'unsupported',
    });
  },
);

it('refuses without an approved tracker and validates static allowlist configuration', () => {
  const h = fixture();
  for (const allowlist of [[], [alternative]])
    expect(admitTorrentMetainfo(h.raw, h.expected, allowlist)).toEqual({
      state: 'refused',
      reason: 'no_allowed_tracker',
    });
  for (const bad of [
    'file:///tmp/seed',
    'https://user@tracker.example/announce',
    'https://tracker.example/#fragment',
    'not-a-url',
  ])
    expect(() => admitTorrentMetainfo(h.raw, h.expected, [bad])).toThrow(RangeError);
});

it.each([
  '',
  'degarbage',
  'd04:infodee',
  'd4:infode4:infodee',
  'd1:bi1e1:ai2ee',
  'd4:info',
  'd4:infol1:a',
  'd4:info1:x1:ae',
])('refuses malformed/canonical-ambiguous envelopes (case %#)', (encoded) => {
  const h = fixture();
  expect(admitTorrentMetainfo(Buffer.from(encoded), h.expected, [approved])).toEqual({
    state: 'refused',
    reason: 'malformed',
  });
});

it.each([
  Buffer.from('i01e'),
  Buffer.from('i-0e'),
  Buffer.from('i9007199254740992e'),
  Buffer.from([105, 0xb1, 101]),
  Buffer.from('01:x'),
])(
  'rejects invalid scalar encodings even in otherwise admissible discarded fields (case %#)',
  (encoded) => {
    const h = fixture();
    const raw = Buffer.concat([Buffer.from('d1:a'), encoded, h.raw.subarray(1)]);
    expect(admitTorrentMetainfo(raw, h.expected, [approved])).toEqual({
      state: 'refused',
      reason: 'malformed',
    });
  },
);

it('bounds nodes and nesting on otherwise admissible discarded envelope fields', () => {
  const h = fixture();
  let nested: FixtureValue = '';
  for (let depth = 1; depth <= 16; depth += 1) {
    nested = [nested];
    const result = admitTorrentMetainfo(envelope(h.info, { a: nested }), h.expected, [approved]);
    expect(result.state).toBe(depth <= 15 ? 'admitted' : 'refused');
  }
  // Root, list, announce, info dictionary and its four values occupy eight nodes.
  expect(
    admitTorrentMetainfo(envelope(h.info, { a: Array<string>(4088).fill('') }), h.expected, [
      approved,
    ]).state,
  ).toBe('admitted');
  expect(
    admitTorrentMetainfo(envelope(h.info, { a: Array<string>(4089).fill('') }), h.expected, [
      approved,
    ]),
  ).toEqual({ state: 'refused', reason: 'malformed' });
  expect(
    admitTorrentMetainfo(envelope(h.info, { a: Number.MAX_SAFE_INTEGER }), h.expected, [approved])
      .state,
  ).toBe('admitted');
});

it('bounds otherwise valid input bytes and refuses concurrent shared-buffer mutation', () => {
  const h = fixture();
  function padded(size: number): Buffer {
    let padding = size - envelope(h.info, { a: Buffer.alloc(0) }).length;
    for (let attempt = 0; attempt < 4; attempt += 1) {
      const raw = envelope(h.info, { a: Buffer.alloc(padding) });
      if (raw.length === size) return raw;
      padding += size - raw.length;
    }
    throw new Error('Unable to construct exact byte-bound fixture');
  }
  expect(
    admitTorrentMetainfo(padded(MAX_TORRENT_METAINFO_BYTES), h.expected, [approved]).state,
  ).toBe('admitted');
  expect(
    admitTorrentMetainfo(padded(MAX_TORRENT_METAINFO_BYTES + 1), h.expected, [approved]),
  ).toEqual({ state: 'refused', reason: 'malformed' });
  const shared = new Uint8Array(new SharedArrayBuffer(h.raw.byteLength));
  shared.set(h.raw);
  expect(admitTorrentMetainfo(shared, h.expected, [approved])).toEqual({
    state: 'refused',
    reason: 'malformed',
  });
});

const video = { path: ['movie.mp4'], length: 6 };
const pad = { attr: 'p', path: ['.____padding_file', '1'], length: 2 };
function archive(files: FixtureValue[]) {
  const info = encode({
    files,
    name: 'fixture',
    'piece length': 4,
    pieces: Buffer.concat(
      ['prev', 'abcd', 'ef\0\0'].map((x) => createHash('sha1').update(x).digest()),
    ),
  });
  const expected = {
    reference: createHash('sha1').update(info).digest('hex'),
    filename: 'movie.mp4',
    identifier: 'fixture',
    expectedBytes: 6,
  };
  return { raw: envelope(info), expected };
}

it('selects an aligned MP4 and hashes declared padding without serving it', async () => {
  const { raw, expected } = archive([{ path: ['other.mp4'], length: 4 }, video, pad]);
  const pin = { ...expected, infoHash: expected.reference, payloadBytes: expected.expectedBytes };
  expect(admitTorrentMetainfo(raw, expected, [approved]).state).toBe('refused');
  expect(
    admitTorrentMetainfo(raw, expected, [approved], { ...pin, filename: 'other.mp4' }).state,
  ).toBe('refused');
  const admitted = admitTorrentMetainfo(raw, expected, [approved], pin);
  if (admitted.state !== 'admitted') throw new Error('Expected selected MP4');
  expect(admitted.artifact.sourceName).toBe('movie.mp4');
  expect(
    admitTorrentMetainfo(admitted.artifact.copyMetainfo(), expected, [approved], pin).state,
  ).toBe('admitted');
  const selection = selectArchiveMovie(raw, expected);
  expect(selection).toMatchObject({
    torrentBytes: 12,
    offset: 4,
    firstPiece: 1,
    layout: { fileSize: 6, tailPaddingBytes: 2 },
  });
  if (!selection) throw new Error('Missing aligned video');
  const reader = createVerifiedPreparationReader(selection.layout);
  const data = Buffer.from('abcdef');
  const file = {
    read: async (buffer: Buffer, offset: number, length: number, position: number) => ({
      bytesRead: data.copy(buffer, offset, position, position + length),
    }),
  };
  expect(await reader.read(file, 0)).toEqual(Buffer.from('abcd'));
  expect(await reader.read(file, 1)).toEqual(Buffer.from('ef'));
  data[5] = 0;
  expect(await reader.read(file, 1)).toBeUndefined();
  expect(selectArchiveMovie(raw, { ...expected, reference: '0'.repeat(40) })).toBeUndefined();
  expect(selectArchiveMovie(raw, { ...expected, expectedBytes: 12 })).toBeUndefined();
  expect(selectArchiveMovie(raw, { ...expected, filename: 'absent.mp4' })).toBeUndefined();
  expect(() =>
    fingerprintPreparationLayout({ ...selection.layout, tailPaddingBytes: 1 }),
  ).toThrow();
  expect(
    fingerprintPreparationLayout({
      fileSize: 6,
      pieceSize: 4,
      pieceHashes: selection.layout.pieceHashes,
    }),
  ).not.toBe(selection.layoutFingerprint);
});

it.each(
  [
    [{ path: ['other'], length: 4 }, video, { path: ['real'], length: 2 }],
    [{ path: ['other'], length: 3 }, video, pad],
    [{ path: ['..'], length: 4 }, video, pad],
    [{ path: ['movie.mp4'], length: 4 }, video, pad],
    [{ path: ['other'], length: 4 }, video, { ...pad, length: 1 }],
    [{ path: ['other'], length: 4 }, video, { ...pad, attr: 'l' }],
  ].map((files) => ({ files })),
)('refuses unsafe archive geometry $files', ({ files }) => {
  const { raw, expected } = archive(files);
  expect(selectArchiveMovie(raw, expected)).toBeUndefined();
});
