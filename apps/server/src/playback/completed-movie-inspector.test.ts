import { createHash } from 'node:crypto';
import { Writable } from 'node:stream';
import { startBufferTarget } from '@popcorntv/shared';
import type { StreamInfo } from '@popcorntv/shared';
import { describe, expect, it, vi } from 'vitest';
import type { TmdbClient } from '../metadata/tmdb-client.js';
import type { CacheFiles } from '../retrieval/cache-files.js';
import type { CacheGeneration } from '../retrieval/cache-repository.js';
import type { QbittorrentControlResult } from '../retrieval/qbittorrent-control.js';
import { fingerprintPreparationLayout } from '../retrieval/verified-ranges.js';
import type { PreparationPieceLayout } from '../retrieval/verified-ranges.js';
import { CompletedMovieInspector } from './completed-movie-inspector.js';
import type { RetrievedMovieBinding } from './retrieved-movie-repository.js';
import type { VerifiedCaptionExtractor } from './verified-caption-extractor.js';
import type { VerifiedPrefixProbe } from './verified-ffprobe.js';

// ---------------------------------------------------------------- MP4 fixtures

function word(value: number): Buffer {
  const result = Buffer.alloc(4);
  result.writeUInt32BE(value);
  return result;
}
function wide(value: bigint): Buffer {
  const result = Buffer.alloc(8);
  result.writeBigUInt64BE(value);
  return result;
}
function box(type: string, ...parts: Buffer[]): Buffer {
  const body = Buffer.concat(parts);
  return Buffer.concat([word(body.length + 8), Buffer.from(type, 'latin1'), body]);
}
function track(type: string, fixed: number, extra: Buffer, tables: Buffer[] = []): Buffer {
  const entry = Buffer.alloc(fixed);
  entry.writeUInt16BE(1, 6);
  const stsd = box('stsd', word(0), word(1), box(type, entry, extra));
  const dref = box('dref', word(0), word(1), box('url ', word(1)));
  return box('trak', box('mdia', box('minf', box('dinf', dref), box('stbl', stsd, ...tables))));
}
const video = () => track('avc1', 78, box('avcC', Buffer.from('configuration')));
const audio = () => track('mp4a', 28, box('esds', Buffer.from('configuration')));
const subtitle = (tables: Buffer[] = []) => track('tx3g', 38, box('ftab', Buffer.alloc(2)), tables);
const ftyp = () => box('ftyp', Buffer.from('isom0000'));

interface Mp4Options {
  readonly subtitles?: number;
  readonly mdat?: Buffer;
  readonly tail?: readonly Buffer[];
}
/** Complete front-indexed file: ftyp, free, moov, mdat, then optional trailing boxes. */
function completeMp4(options: Mp4Options = {}): Buffer {
  const subtitles = Array.from({ length: options.subtitles ?? 1 }, () => subtitle());
  return Buffer.concat([
    ftyp(),
    box('free', Buffer.alloc(40)),
    box('moov', video(), audio(), ...subtitles),
    options.mdat ?? box('mdat', Buffer.alloc(300, 7)),
    ...(options.tail ?? [box('free', Buffer.alloc(40))]),
  ]);
}

const PARTIAL_PIECE = 65_536;
/** Two 64 KiB pieces; ftyp + moov + one tx3g cue + terminal length field sit in piece 0. */
function partialMp4(withTables = true): Buffer {
  const head = (start: number) =>
    Buffer.concat([
      ftyp(),
      box(
        'moov',
        video(),
        audio(),
        subtitle(
          withTables
            ? [
                box('stsz', ...[0, 0, 2, 4, 2].map(word)),
                box('stco', ...[0, 2, start, start + 20].map(word)),
                box('stsc', ...[0, 1, 1, 1, 1].map(word)),
                box('stts', ...[0, 2, 1, 10, 1, 0].map(word)),
              ]
            : [],
        ),
      ),
    ]);
  const mdatAt = head(0).length;
  const prefix = head(mdatAt + 8);
  const total = PARTIAL_PIECE * 2;
  const mdat = Buffer.concat([
    word(total - mdatAt),
    Buffer.from('mdat', 'latin1'),
    Buffer.alloc(total - mdatAt - 8),
  ]);
  const file = Buffer.concat([prefix, mdat]);
  file.writeUInt16BE(2, mdatAt + 8);
  file.write('hi', mdatAt + 10, 'latin1');
  return file;
}

function layoutOf(bytes: Buffer, pieceSize: number): PreparationPieceLayout {
  const pieceHashes: string[] = [];
  for (let at = 0; at < bytes.length; at += pieceSize)
    pieceHashes.push(
      createHash('sha1')
        .update(bytes.subarray(at, at + pieceSize))
        .digest('hex'),
    );
  return { fileSize: bytes.length, pieceSize, pieceHashes };
}

// ------------------------------------------------------------------- doubles

const STREAMS: readonly StreamInfo[] = [
  { type: 'video', codec: 'h264', width: 1920, height: 1080, language: null },
  { type: 'audio', codec: 'aac', width: null, height: null, language: 'eng' },
  { type: 'subtitle', codec: 'mov_text', width: null, height: null, language: 'fre' },
];
const stream = (type: StreamInfo['type'], codec: string, language: string | null): StreamInfo => ({
  type,
  codec,
  width: null,
  height: null,
  language,
});
const CAPTIONS = 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nBonjour\n';
const DURATION = 7200;
const IDENTITY = {
  device: '1',
  inode: '2',
  birthtimeNs: '3',
  directoryInode: '4',
  directoryBirthtimeNs: '5',
};

interface Setup {
  readonly bytes: Buffer;
  readonly pieceSize: number;
  /** Pieces the torrent client reports as completed; defaults to all of them. */
  readonly completed?: readonly number[];
  /** Bytes physically present in the cache file; defaults to all of them. */
  readonly readable?: number;
  readonly ids?: readonly string[];
}

function harness(setup: Setup) {
  const { bytes, pieceSize } = setup;
  const layout = layoutOf(bytes, pieceSize);
  const fingerprint = fingerprintPreparationLayout(layout);
  const ids = setup.ids ?? ['generation'];
  const rows: CacheGeneration[] = ids.map((id) => ({
    id,
    attemptId: `attempt-${id}`,
    backend: 'qbittorrent',
    upstreamReference: `ref-${id}`,
    sourceId: `source-${id}`,
    layoutFingerprint: fingerprint,
    expectedBytes: bytes.length,
    reservedBytes: bytes.length + 65_536,
    cacheObject: { ...IDENTITY },
    reconciledEpoch: 'epoch',
    coverageRevision: 1,
    verifiedRanges: [],
    lastOpenedAt: 0,
    lastPlayedAt: null,
    favourite: false,
    priority: 1,
  }));
  const bindingOf = (id = ids[0] ?? 'generation'): RetrievedMovieBinding => ({
    tmdbId: 603,
    targetId: 'target',
    generationId: id,
    attemptId: `attempt-${id}`,
    backend: 'qbittorrent',
    upstreamReference: `ref-${id}`,
    sourceId: `source-${id}`,
    layoutFingerprint: fingerprint,
    fileSize: bytes.length,
  });
  const state = {
    current: true,
    clock: 1_000,
    observedAt: 5_000,
    /** Generation the client reports as bound; defaults to the first one. */
    observedId: ids[0] ?? 'generation',
    completed: setup.completed ?? layout.pieceHashes.map((_hash, index) => index),
    readable: setup.readable ?? bytes.length,
    layout,
    confirmed: true,
    vpnReady: true,
    ratePolicyEnforced: true,
    phase: 'running' as 'paused' | 'running' | 'failed',
    degradeFrom: Number.POSITIVE_INFINITY,
    degradeMode: 'unavailable' as 'unavailable' | 'vpn' | 'rate',
    observeCalls: 0,
    fileCalls: 0,
    corruptFromCall: Number.POSITIVE_INFINITY,
    onRead: () => {},
    pinOk: true,
    unpinOk: true,
    expected: [] as unknown[],
  };
  const observe = vi.fn(async (): Promise<QbittorrentControlResult> => {
    state.observeCalls += 1;
    const degraded = state.observeCalls >= state.degradeFrom;
    if (!state.confirmed || (degraded && state.degradeMode === 'unavailable'))
      return { state: 'unavailable' };
    return {
      state: 'confirmed',
      observation: {
        observedAtMs: state.observedAt,
        binding: {
          ...bindingOf(state.observedId),
          expectedBytes: bytes.length,
        },
        phase: state.phase,
        downloadLimitBytesPerSecond: 0,
        vpnReady: state.vpnReady && !(degraded && state.degradeMode === 'vpn'),
        ratePolicyEnforced: state.ratePolicyEnforced && !(degraded && state.degradeMode === 'rate'),
        sequential: true,
        layout: state.layout,
        completedPieces: state.completed,
      },
    };
  });
  const waitForIdle = vi.fn(async () => {});
  const read = vi.fn(async (buffer: Buffer, offset: number, length: number, position: number) => {
    state.onRead();
    const source = state.fileCalls >= state.corruptFromCall ? Buffer.alloc(bytes.length) : bytes;
    const end = Math.min(position + length, state.readable);
    const count = Math.max(0, end - position);
    return { bytesRead: source.copy(buffer, offset, position, position + count) };
  });
  const files: Pick<CacheFiles, 'read'> = {
    async read(_id, expected, use) {
      state.fileCalls += 1;
      state.expected.push(expected);
      return use({ read });
    },
  };
  const cache = {
    isCurrent: () => state.current,
    pin: vi.fn((): string | undefined => (state.pinOk ? 'pin' : undefined)),
    unpin: vi.fn(() => state.unpinOk),
  };
  const probe = vi.fn<VerifiedPrefixProbe>(async () => ({
    durationSec: DURATION,
    streams: STREAMS,
  }));
  const captions = vi.fn<VerifiedCaptionExtractor>(async () => CAPTIONS);
  const details = vi.fn<TmdbClient['details']>(async () => ({
    id: 603,
    originalLanguage: 'en',
    title: 'The Matrix',
    overview: '',
    genres: [],
    date: '1999-03-31',
    runtimeMin: 136,
    vote_average: 8,
    vote_count: 1,
    poster_path: null,
    backdrop_path: null,
    cast: [],
  }));
  const logger = { warn: vi.fn() };
  const inspector = new CompletedMovieInspector({
    cache,
    repository: { list: () => rows },
    files,
    control: { observe, waitForIdle },
    metadata: { details },
    probe,
    captions,
    logger,
    now: () => state.clock,
  });
  const signal = new AbortController().signal;
  /** First poll starts the background inspection; wait for it to settle. */
  const prepare = async (binding = bindingOf()) => {
    expect(await inspector.inspect(binding, signal)).toBeUndefined();
    await inspector.drain();
  };
  return {
    inspector,
    rows,
    state,
    layout,
    bindingOf,
    observe,
    waitForIdle,
    read,
    cache,
    probe,
    captions,
    details,
    logger,
    signal,
    prepare,
  };
}
type Harness = ReturnType<typeof harness>;

const complete = (options?: Mp4Options) => harness({ bytes: completeMp4(options), pieceSize: 64 });
const partial = (options: { withTables?: boolean; readable?: number } = {}) =>
  harness({
    bytes: partialMp4(options.withTables),
    pieceSize: PARTIAL_PIECE,
    completed: [0],
    readable: options.readable ?? PARTIAL_PIECE,
  });

const unpinned = (h: Harness) =>
  expect(h.cache.unpin).toHaveBeenCalledTimes(h.cache.pin.mock.calls.length);

// -------------------------------------------------------------------- guards

describe('admission guards', () => {
  it('refuses an aborted caller before looking at the cache', async () => {
    const h = complete();
    const abort = new AbortController();
    abort.abort(new Error('caller left'));
    await expect(h.inspector.inspect(h.bindingOf(), abort.signal)).rejects.toThrow('caller left');
    expect(h.observe).not.toHaveBeenCalled();
  });

  it.each([
    ['the cache is fenced', (h: Harness) => (h.state.current = false)],
    ['the generation row is gone', (h: Harness) => h.rows.splice(0)],
    ['the cache file is gone', (h: Harness) => (h.rows[0]!.cacheObject = null)],
    ['the row is not reconciled', (h: Harness) => (h.rows[0]!.reconciledEpoch = null)],
    ['the attempt differs', (h: Harness) => (h.rows[0]!.attemptId = 'other')],
    ['the backend differs', (h: Harness) => (h.rows[0]!.backend = 'other')],
    ['the upstream reference differs', (h: Harness) => (h.rows[0]!.upstreamReference = 'other')],
    ['the source differs', (h: Harness) => (h.rows[0]!.sourceId = 'other')],
    ['the layout fingerprint differs', (h: Harness) => (h.rows[0]!.layoutFingerprint = 'other')],
    ['the expected size differs', (h: Harness) => (h.rows[0]!.expectedBytes += 1)],
  ])('refuses the binding when %s', async (_name, change) => {
    const h = complete();
    change(h);
    await expect(h.inspector.inspect(h.bindingOf(), h.signal)).rejects.toThrow(
      'Movie generation changed',
    );
    expect(h.observe).not.toHaveBeenCalled();
    expect(h.probe).not.toHaveBeenCalled();
  });

  it.each([
    ['not confirmed by the control channel', (h: Harness) => (h.state.confirmed = false)],
    ['VPN not ready', (h: Harness) => (h.state.vpnReady = false)],
    ['rate policy not enforced', (h: Harness) => (h.state.ratePolicyEnforced = false)],
    ['transfer failed', (h: Harness) => (h.state.phase = 'failed')],
    [
      'upstream layout differing from the accepted fingerprint',
      (h: Harness) =>
        (h.state.layout = {
          ...h.layout,
          pieceHashes: h.layout.pieceHashes.map(() => '0'.repeat(40)),
        }),
    ],
  ])('inspects nothing while the transfer is %s', async (_name, change) => {
    const h = complete();
    change(h);
    await h.prepare();
    expect(h.probe).not.toHaveBeenCalled();
    expect(h.cache.pin).not.toHaveBeenCalled();
  });
});

// ------------------------------------------------------ complete file, happy

describe('complete movie file', () => {
  it('inspects once in the background, then serves a verified observation', async () => {
    const h = complete();
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(1);
    expect(h.details).toHaveBeenCalledWith('movie', 603, expect.any(AbortSignal));
    expect(h.state.expected[0]).toEqual(IDENTITY);
    unpinned(h);
    expect(h.waitForIdle).toHaveBeenCalled();

    const target = startBufferTarget({
      fileSizeBytes: h.layout.fileSize,
      durationSec: DURATION,
      startSec: 0,
      measuredBitsPerSec: null,
      verifiedContiguousBytes: 0,
    });
    const observation = await h.inspector.inspect(h.bindingOf(), h.signal);
    expect(observation).toEqual({
      ...h.bindingOf(),
      layout: h.layout,
      durationSec: DURATION,
      measuredBitsPerSec: null,
      observedAtMs: 1_000,
      vpnReady: true,
      container: 'mp4',
      frontIndexed: true,
      encrypted: false,
      frenchCaptions: { complete: true, text: CAPTIONS },
      media: { streams: STREAMS, originalLanguage: 'en' },
      verifiedStartBytes: Math.ceil(target.targetBytes),
    });
    expect(h.probe).toHaveBeenCalledTimes(1);
    unpinned(h);
  });

  it('reports the older of the poll time and the fresh transfer observation', async () => {
    const h = complete();
    await h.prepare();
    h.state.observedAt = 400;
    expect((await h.inspector.inspect(h.bindingOf(), h.signal))?.observedAtMs).toBe(400);
  });

  it('treats an unknown original language as null', async () => {
    const h = complete();
    h.details.mockResolvedValueOnce({
      ...(await h.details('movie', 1)),
      originalLanguage: undefined,
    });
    await h.prepare();
    const observation = await h.inspector.inspect(h.bindingOf(), h.signal);
    expect(observation?.media.originalLanguage).toBeNull();
  });

  it('uses the French mov_text track whatever the case or ISO code', async () => {
    const h = complete({ subtitles: 3 });
    h.probe.mockResolvedValue({
      durationSec: DURATION,
      streams: [
        stream('video', 'h264', null),
        stream('audio', 'aac', 'eng'),
        stream('subtitle', 'mov_text', 'eng'),
        stream('subtitle', 'subrip', 'fra'),
        stream('subtitle', 'mov_text', 'FRA'),
      ],
    });
    await h.prepare();
    expect(h.captions).toHaveBeenCalledWith(expect.any(Function), 2, expect.any(AbortSignal));
  });

  it('feeds the caption extractor with the hash-verified file bytes', async () => {
    const h = complete();
    const received: Buffer[] = [];
    h.captions.mockImplementation(async (input, _index, signal) => {
      await input(
        new Writable({
          write(chunk: Buffer, _encoding, done) {
            received.push(Buffer.from(chunk));
            done();
          },
        }),
        signal,
      );
      return CAPTIONS;
    });
    await h.prepare();
    expect(Buffer.concat(received)).toEqual(completeMp4());
    unpinned(h);
  });

  it('accepts every legal top-level framing after the movie box', async () => {
    const framings: [string, Mp4Options][] = [
      ['no trailing box', { tail: [] }],
      ['skip and wide boxes', { tail: [box('skip', Buffer.alloc(3)), box('wide')] }],
      [
        'a 64-bit sized free box',
        { tail: [Buffer.concat([word(1), Buffer.from('free'), wide(24n), Buffer.alloc(8)])] },
      ],
      ['a second media box', { tail: [box('mdat', Buffer.alloc(9))] }],
      [
        'a 64-bit sized media box',
        {
          mdat: Buffer.concat([word(1), Buffer.from('mdat'), wide(16n + 50n), Buffer.alloc(50)]),
          tail: [],
        },
      ],
      [
        'a media box running to the end of the file',
        { mdat: Buffer.concat([word(0), Buffer.from('mdat'), Buffer.alloc(120)]), tail: [] },
      ],
    ];
    for (const [, options] of framings) {
      const h = complete(options);
      await h.prepare();
      expect(h.captions).toHaveBeenCalledTimes(1);
      expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeDefined();
    }
  });

  it('starts a single inspection however often it is polled meanwhile', async () => {
    const h = complete();
    let release: () => void = () => {};
    h.probe.mockImplementation(
      () =>
        new Promise((resolve) => {
          release = () => resolve({ durationSec: DURATION, streams: STREAMS });
        }),
    );
    await h.inspector.inspect(h.bindingOf(), h.signal);
    await vi.waitFor(() => expect(h.probe).toHaveBeenCalledTimes(1));
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
    expect(h.probe).toHaveBeenCalledTimes(1);
    release();
    await h.inspector.drain();
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeDefined();
  });
});

// ----------------------------------------------- complete file, rejected media

describe('complete movie file that cannot be admitted', () => {
  async function refused(h: Harness) {
    await h.prepare();
    expect(h.logger.warn).toHaveBeenCalledWith(
      { event: 'playback.retrieved.inspection_unavailable' },
      'Completed movie inspection unavailable',
    );
    unpinned(h);
    // Nothing was remembered: the next poll is still not served.
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
    await h.inspector.drain();
  }

  it.each<[string, StreamInfo[], number | null]>([
    ['no duration', [...STREAMS], null],
    ['a zero duration', [...STREAMS], 0],
    ['a negative duration', [...STREAMS], -3],
    ['a non-H.264 video', [stream('video', 'hevc', null), STREAMS[1]!, STREAMS[2]!], DURATION],
    ['a non-AAC audio', [STREAMS[0]!, stream('audio', 'mp3', 'eng'), STREAMS[2]!], DURATION],
    ['a missing audio stream', [STREAMS[0]!, STREAMS[2]!], DURATION],
    ['a missing video stream', [STREAMS[1]!, STREAMS[2]!], DURATION],
    ['a missing subtitle stream', [STREAMS[0]!, STREAMS[1]!], DURATION],
    [
      'no French subtitle',
      [STREAMS[0]!, STREAMS[1]!, stream('subtitle', 'mov_text', 'eng')],
      DURATION,
    ],
    [
      'a French subtitle in another codec',
      [STREAMS[0]!, STREAMS[1]!, stream('subtitle', 'subrip', 'fre')],
      DURATION,
    ],
    [
      'a subtitle without language',
      [STREAMS[0]!, STREAMS[1]!, stream('subtitle', 'mov_text', null)],
      DURATION,
    ],
  ])('refuses %s', async (_name, streams, durationSec) => {
    const h = complete();
    h.probe.mockResolvedValue({ durationSec, streams });
    await refused(h);
    expect(h.captions).not.toHaveBeenCalled();
    expect(h.details).not.toHaveBeenCalled();
  });

  it('refuses a protected MP4 before spawning any probe', async () => {
    const bytes = completeMp4();
    bytes.write('encv', bytes.indexOf('avc1'), 'latin1');
    const h = harness({ bytes, pieceSize: 64 });
    await refused(h);
    expect(h.probe).not.toHaveBeenCalled();
  });

  it('refuses a file whose front is not an indexed MP4', async () => {
    const h = harness({ bytes: Buffer.alloc(300, 1), pieceSize: 64 });
    await refused(h);
    expect(h.probe).not.toHaveBeenCalled();
  });

  it.each([
    ['an unknown box after the media', [box('junk', Buffer.alloc(4))]],
    ['a second movie box', [box('moov', Buffer.alloc(4))]],
    ['trailing bytes too short for a box header', [Buffer.alloc(5)]],
    ['a 64-bit box cut short', [Buffer.concat([word(1), Buffer.from('free')])]],
    [
      'a 64-bit box beyond the safe integer range',
      [Buffer.concat([word(1), Buffer.from('free'), wide(2n ** 63n)])],
    ],
    ['a box smaller than its header', [Buffer.concat([word(4), Buffer.from('free')])]],
    [
      'a zero-sized box which is not the media box',
      [Buffer.concat([word(0), Buffer.from('free')])],
    ],
    ['a box running past the end of the file', [Buffer.concat([word(900), Buffer.from('free')])]],
    ['more than 4096 top-level boxes', Array.from({ length: 4100 }, () => box('free'))],
  ])('refuses %s', async (_name, tail) => {
    const h = complete({ tail });
    await refused(h);
    expect(h.captions).not.toHaveBeenCalled();
  });

  it('refuses a file without media box', async () => {
    const h = complete({ mdat: Buffer.alloc(0), tail: [] });
    await refused(h);
    expect(h.captions).not.toHaveBeenCalled();
  });

  it('refuses framing when a header piece no longer matches its hash', async () => {
    const h = complete();
    // Call 1 is the verified prefix probe, call 2 the framing walk.
    h.state.corruptFromCall = 2;
    await refused(h);
    expect(h.probe).toHaveBeenCalledTimes(1);
    expect(h.captions).not.toHaveBeenCalled();
  });

  it.each([
    ['empty', ''],
    ['not WebVTT', 'hello'],
    ['without any cue', 'WEBVTT\n'],
    [
      'with a cue after the end of the movie',
      'WEBVTT\n\n03:00:00.000 --> 03:00:01.000\nToo late\n',
    ],
  ])('refuses captions which are %s', async (_name, text) => {
    const h = complete();
    h.captions.mockResolvedValue(text);
    await refused(h);
    expect(h.details).not.toHaveBeenCalled();
  });

  it.each([
    ['the probe fails', (h: Harness) => h.probe.mockRejectedValue(new Error('ffprobe died'))],
    ['the extractor fails', (h: Harness) => h.captions.mockRejectedValue(new Error('ffmpeg died'))],
    ['TMDB fails', (h: Harness) => h.details.mockRejectedValue(new Error('offline'))],
    [
      'the cache is fenced while TMDB answers',
      (h: Harness) =>
        h.details.mockImplementation(async () => {
          h.state.current = false;
          throw new Error('unreached');
        }),
    ],
    [
      'the file is replaced while TMDB answers',
      (h: Harness) => {
        const answer = h.details.getMockImplementation();
        h.details.mockImplementation(async (...args) => {
          h.rows[0]!.cacheObject = { ...IDENTITY, inode: '99' };
          return answer ? answer(...args) : Promise.reject(new Error('unreached'));
        });
      },
    ],
  ])('swallows the failure and logs once when %s', async (_name, arrange) => {
    const h = complete();
    arrange(h);
    await h.prepare();
    expect(h.logger.warn).toHaveBeenCalledTimes(1);
    unpinned(h);
  });

  it('reports the cache fenced during the inspection instead of publishing stale evidence', async () => {
    const h = complete();
    h.captions.mockImplementation(async () => {
      h.state.current = false;
      return CAPTIONS;
    });
    await h.prepare();
    expect(h.logger.warn).toHaveBeenCalledTimes(1);
    h.state.current = true;
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
  });

  it('lets the pin failure surface as an unavailable inspection', async () => {
    const h = complete();
    h.state.pinOk = false;
    await h.prepare();
    expect(h.logger.warn).toHaveBeenCalledTimes(1);
    expect(h.probe).not.toHaveBeenCalled();
  });

  it.each([
    [4_999, 1],
    [5_000, 2],
  ])(
    'backs a failed complete file off five seconds from settlement (%i ms later: %i probes)',
    async (elapsed, probes) => {
      const h = complete();
      h.probe.mockRejectedValueOnce(new Error('transient'));
      await h.prepare();
      h.state.clock = 1_000 + elapsed;
      await h.inspector.inspect(h.bindingOf(), h.signal);
      await h.inspector.drain();
      expect(h.probe).toHaveBeenCalledTimes(probes);
    },
  );

  it('doubles the back-off after each repeated failure of the same file', async () => {
    const h = complete();
    h.probe.mockRejectedValue(new Error('unsupported captions'));
    await h.prepare();
    h.state.clock = 6_000;
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(2);
    h.state.clock = 15_999;
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(2);
    h.state.clock = 16_000;
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(3);
    h.state.clock = 35_999;
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(3);
  });

  it('serves a complete file once its retry after the back-off succeeds', async () => {
    const h = complete();
    h.probe.mockRejectedValueOnce(new Error('transient'));
    await h.prepare();
    h.state.clock = 6_000;
    await h.prepare();
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeDefined();
    expect(h.logger.warn).toHaveBeenCalledTimes(1);
  });

  it('never re-runs a permanently inadmissible complete file on every poll', async () => {
    const h = complete();
    h.probe.mockRejectedValue(new Error('unsupported codec'));
    for (let poll = 0; poll < 5; poll += 1) await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(1);
    expect(h.logger.warn).toHaveBeenCalledTimes(1);
  });

  it('lets another film start while a failed one backs off', async () => {
    const h = harness({ bytes: completeMp4(), pieceSize: 64, ids: ['first', 'second'] });
    h.probe.mockRejectedValueOnce(new Error('transient'));
    await h.prepare(h.bindingOf('first'));
    h.state.observedId = 'second';
    await h.prepare(h.bindingOf('second'));
    expect(h.probe).toHaveBeenCalledTimes(2);
    expect(await h.inspector.inspect(h.bindingOf('second'), h.signal)).toBeDefined();
  });
});

// -------------------------------------------------------- partial (front only)

describe('partially retrieved movie file', () => {
  it('waits until 64 KiB are contiguous', async () => {
    const h = partial();
    h.state.completed = [1];
    await h.prepare();
    expect(h.probe).not.toHaveBeenCalled();
    h.state.completed = [];
    await h.prepare();
    expect(h.probe).not.toHaveBeenCalled();
  });

  it('inspects the verified prefix and serves it once the start buffer is verified', async () => {
    const h = partial();
    const received: Buffer[] = [];
    h.captions.mockImplementation(async (input, index, signal) => {
      expect(index).toBe(0);
      await input(
        new Writable({
          write(chunk: Buffer, _encoding, done) {
            received.push(Buffer.from(chunk));
            done();
          },
        }),
        signal,
      );
      return CAPTIONS;
    });
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(1);
    expect(h.logger.warn).not.toHaveBeenCalled();
    // The extractor gets exactly the verified first piece, not unverified or missing bytes.
    expect(Buffer.concat(received)).toEqual(partialMp4().subarray(0, PARTIAL_PIECE));
    const observation = await h.inspector.inspect(h.bindingOf(), h.signal);
    expect(observation).toMatchObject({
      durationSec: DURATION,
      frenchCaptions: { complete: true, text: CAPTIONS },
      verifiedStartBytes: expect.any(Number),
    });
    expect(observation?.verifiedStartBytes).toBeLessThanOrEqual(PARTIAL_PIECE);
    unpinned(h);
  });

  it('refuses captions whose cue count differs from the indexed prefix', async () => {
    const h = partial();
    h.captions.mockResolvedValue(`${CAPTIONS}\n00:00:03.000 --> 00:00:04.000\nSecond cue\n`);
    await h.prepare();
    expect(h.logger.warn).toHaveBeenCalledTimes(1);
  });

  it('silently keeps waiting when the prefix has no complete dialogue index', async () => {
    const h = partial({ withTables: false });
    await h.prepare();
    expect(h.probe).not.toHaveBeenCalled();
    expect(h.logger.warn).not.toHaveBeenCalled();
    expect(h.captions).not.toHaveBeenCalled();
  });

  it('silently keeps waiting when the verified prefix is not front-indexed', async () => {
    const h = partial({ readable: 20 });
    await h.prepare();
    expect(h.probe).not.toHaveBeenCalled();
    expect(h.logger.warn).not.toHaveBeenCalled();
  });

  it('backs off five seconds after a failed attempt', async () => {
    const h = partial();
    h.probe.mockRejectedValue(new Error('ffprobe died'));
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(1);
    h.state.clock = 5_999;
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(1);
    h.state.clock = 6_000;
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(2);
    expect(h.logger.warn).toHaveBeenCalledTimes(2);
  });

  it('scans the completed file at once after a failed prefix attempt', async () => {
    const h = partial();
    h.probe.mockRejectedValueOnce(new Error('ffprobe died'));
    await h.prepare();
    h.state.completed = h.layout.pieceHashes.map((_hash, index) => index);
    h.state.readable = Number.POSITIVE_INFINITY;
    await h.prepare();
    expect(h.probe).toHaveBeenCalledTimes(2);
  });

  it('backs off after an inconclusive attempt too', async () => {
    const h = partial({ withTables: false });
    await h.prepare();
    await h.prepare();
    h.state.clock = 6_000;
    await h.prepare();
    // Each attempt takes two pins (inspection + prober): two attempts, not three.
    expect(h.cache.pin).toHaveBeenCalledTimes(4);
  });

  it('keeps polling an inconclusive prefix every five seconds', async () => {
    const h = partial({ withTables: false });
    await h.prepare();
    h.state.clock = 6_000;
    await h.prepare();
    h.state.clock = 11_000;
    await h.prepare();
    expect(h.cache.pin).toHaveBeenCalledTimes(6);
  });

  it('does not serve before the start buffer is contiguous', async () => {
    const h = partial();
    await h.prepare();
    h.state.completed = [];
    const reads = h.read.mock.calls.length;
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
    expect(h.read.mock.calls).toHaveLength(reads);
  });
});

// -------------------------------------------------------------------- serving

describe('serving a stored inspection', () => {
  async function ready() {
    const h = complete();
    await h.prepare();
    return h;
  }

  it('does not serve while the transfer degrades after the buffer check', async () => {
    for (const mode of ['unavailable', 'vpn', 'rate'] as const) {
      const h = await ready();
      Object.assign(h.state, { degradeFrom: h.state.observeCalls + 2, degradeMode: mode });
      expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
      unpinned(h);
    }
  });

  it('rejects when a start-buffer piece no longer matches its hash, releasing the pin', async () => {
    const h = await ready();
    h.state.corruptFromCall = h.state.fileCalls + 1;
    await expect(h.inspector.inspect(h.bindingOf(), h.signal)).rejects.toThrow(
      'Verified movie buffer unavailable',
    );
    unpinned(h);
    expect(h.waitForIdle).toHaveBeenCalledTimes(2);
  });

  it('rejects when the generation changes while the buffer is read', async () => {
    const h = await ready();
    h.state.onRead = () => {
      h.state.current = false;
    };
    await expect(h.inspector.inspect(h.bindingOf(), h.signal)).rejects.toThrow(
      'Movie generation changed',
    );
    unpinned(h);
  });

  it('rejects when the cache file is replaced after the buffer was read', async () => {
    const h = await ready();
    h.state.onRead = () => {
      h.rows[0]!.cacheObject = { ...IDENTITY, inode: '99' };
    };
    await expect(h.inspector.inspect(h.bindingOf(), h.signal)).rejects.toThrow(
      'Movie generation changed',
    );
    unpinned(h);
  });

  it('stops reading when the caller aborts mid-read and still releases the pin', async () => {
    const h = await ready();
    const abort = new AbortController();
    h.state.onRead = () => abort.abort(new Error('client closed'));
    await expect(h.inspector.inspect(h.bindingOf(), abort.signal)).rejects.toThrow('client closed');
    unpinned(h);
  });

  it('refuses to read without a pin', async () => {
    const h = await ready();
    h.state.pinOk = false;
    const reads = h.read.mock.calls.length;
    await expect(h.inspector.inspect(h.bindingOf(), h.signal)).rejects.toThrow(
      'Movie inspection pin unavailable',
    );
    expect(h.read.mock.calls).toHaveLength(reads);
  });

  it('fails when the pin release is not confirmed, even if the read worked', async () => {
    const h = await ready();
    h.state.unpinOk = false;
    await expect(h.inspector.inspect(h.bindingOf(), h.signal)).rejects.toThrow(
      'Movie inspection release unconfirmed',
    );
  });

  it.each([
    ['another TMDB id', (h: Harness) => ({ ...h.bindingOf(), tmdbId: 1 })],
    ['another target', (h: Harness) => ({ ...h.bindingOf(), targetId: 'other' })],
  ])('forgets the stored evidence for %s and inspects again', async (_name, change) => {
    const h = await ready();
    expect(await h.inspector.inspect(change(h), h.signal)).toBeUndefined();
    await h.inspector.drain();
    expect(h.probe).toHaveBeenCalledTimes(2);
  });

  it.each([
    [
      'the cache file was replaced',
      (h: Harness) => (h.rows[0]!.cacheObject = { ...IDENTITY, inode: '7' }),
    ],
    ['the cache epoch changed', (h: Harness) => (h.rows[0]!.reconciledEpoch = 'epoch-2')],
  ])('forgets the stored evidence when %s', async (_name, change) => {
    const h = await ready();
    change(h);
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
    await h.inspector.drain();
    expect(h.probe).toHaveBeenCalledTimes(2);
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeDefined();
  });

  it('keeps the evidence of the four latest movies only', async () => {
    const ids = ['g0', 'g1', 'g2', 'g3', 'g4'];
    const h = harness({ bytes: completeMp4(), pieceSize: 64, ids });
    for (const id of ids) await h.prepare(h.bindingOf(id));
    expect(h.probe).toHaveBeenCalledTimes(5);
    for (const id of ids.slice(1))
      expect(await h.inspector.inspect(h.bindingOf(id), h.signal)).toBeDefined();
    expect(h.probe).toHaveBeenCalledTimes(5);
    // The oldest one was dropped: it needs a new inspection.
    expect(await h.inspector.inspect(h.bindingOf('g0'), h.signal)).toBeUndefined();
    await h.inspector.drain();
    expect(h.probe).toHaveBeenCalledTimes(6);
  });
});

// -------------------------------------------------------------- stop / drain

describe('shutdown', () => {
  it('drains immediately when nothing runs', async () => {
    const h = complete();
    await expect(h.inspector.drain()).resolves.toBeUndefined();
  });

  it('forgets everything and answers nothing after stop', async () => {
    const h = complete();
    await h.prepare();
    await h.inspector.stop();
    const calls = h.observe.mock.calls.length;
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
    expect(h.observe.mock.calls).toHaveLength(calls);
  });

  it('aborts an inspection in flight and releases its resources', async () => {
    const h = complete();
    h.probe.mockImplementation(
      (_prefix, signal) =>
        new Promise((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(signal.reason));
        }),
    );
    await h.inspector.inspect(h.bindingOf(), h.signal);
    await vi.waitFor(() => expect(h.probe).toHaveBeenCalledTimes(1));
    await h.inspector.stop();
    expect(h.logger.warn).toHaveBeenCalledTimes(1);
    unpinned(h);
    expect(await h.inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
  });

  it('uses the system clock when none is injected', async () => {
    const h = complete();
    const inspector = new CompletedMovieInspector({
      cache: h.cache,
      repository: { list: () => h.rows },
      files: { read: async (_id, _expected, use) => use({ read: h.read }) },
      control: { observe: h.observe, waitForIdle: h.waitForIdle },
      metadata: { details: h.details },
      probe: h.probe,
      captions: h.captions,
      logger: h.logger,
    });
    expect(await inspector.inspect(h.bindingOf(), h.signal)).toBeUndefined();
    await inspector.drain();
    expect(h.probe).toHaveBeenCalledTimes(1);
    expect((await inspector.inspect(h.bindingOf(), h.signal))?.observedAtMs).toBeLessThanOrEqual(
      Date.now(),
    );
  });
});
