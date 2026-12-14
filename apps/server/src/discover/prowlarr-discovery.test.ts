import { afterEach, expect, it, vi } from 'vitest';
import { openDatabase } from '../db/index.js';
import type { TmdbTitleDetails } from '../metadata/tmdb-client.js';
import { createProwlarrDiscovery } from './prowlarr-discovery.js';
import { SourceSearchRepository } from './source-search-repository.js';
import { MovieSourceSearch } from './source-search.js';

const movie: TmdbTitleDetails = {
  id: 603,
  imdbId: 'tt0133093',
  title: 'A film & x=?',
  overview: '',
  genres: [],
  date: '',
  runtimeMin: null,
  vote_average: 0,
  vote_count: 0,
  poster_path: null,
  backdrop_path: null,
  cast: [],
};
const release = {
  guid: 'opaque-private-reference',
  indexerId: 1,
  imdbId: 133093,
  tmdbId: 603,
  protocol: 'torrent',
  size: 100,
  seeders: 12,
  infoHash: 'a'.repeat(40),
  categories: [{ id: 2000 }],
};
const databases: ReturnType<typeof openDatabase>[] = [];
afterEach(() => {
  vi.restoreAllMocks();
  for (const db of databases.splice(0)) db.$client.close();
});

it.each([
  [false, false],
  [true, false],
  [true, true],
])(
  'retains healthy evidence at the deadline without reviving conflicts (conflict=%s, malformed=%s)',
  async (conflict, malformed) => {
    const h = setup([], conflict ? [1, 2, 3] : [1, 2]);
    const deadline = new AbortController();
    const timeout = AbortSignal.timeout.bind(AbortSignal);
    vi.spyOn(AbortSignal, 'timeout').mockImplementation((ms) =>
      ms === 60_000 ? deadline.signal : timeout(ms),
    );
    h.fetch.mockImplementation(async (input) => {
      const url = new URL(String(input));
      if (url.pathname.endsWith('/indexer'))
        return Response.json(
          (conflict ? [1, 2, 3] : [1, 2]).map((id) => ({ id, enable: true, protocol: 'torrent' })),
        );
      if (url.pathname.endsWith('/indexerstatus')) return Response.json([]);
      const indexerId = Number(url.searchParams.get('indexerIds'));
      if (indexerId === 1) return Response.json([release]);
      if (conflict && indexerId === 2)
        return Response.json([
          { ...release, indexerId: 2, size: 200 },
          ...(malformed ? [{ ...release, indexerId: 2, guid: 'magnet://[' }] : []),
        ]);
      deadline.abort(new DOMException('synthetic deadline', 'TimeoutError'));
      return Response.json([]);
    });
    const coordinator = new MovieSourceSearch(h.backoff, h.search);
    const result = await coordinator.search(603);
    expect(result).toMatchObject({
      state: conflict ? 'inconclusive' : 'sources_found',
      candidateCount: conflict ? 0 : 1,
    });
    expect(h.backoff.candidates(603)).toHaveLength(conflict ? 0 : 1);
    expect(h.backoff.deferred(conflict ? 3 : 2)).toBe(true);
    expect(h.backoff.deferred(1)).toBe(false);
  },
);

function setup(releases: unknown = [release], ids = [1], archiveMovie?: typeof mapping) {
  const db = openDatabase(':memory:');
  databases.push(db);
  let now = Date.parse('2026-11-27T12:00:00Z');
  const backoff = new SourceSearchRepository(db, () => now);
  const fetch = vi.fn<typeof globalThis.fetch>(async (input) => {
    const url = new URL(String(input));
    if (url.pathname.endsWith('/indexer'))
      return Response.json(ids.map((id) => ({ id, enable: true, protocol: 'torrent' })));
    if (url.pathname.endsWith('/indexerstatus')) return Response.json([]);
    return Response.json(releases);
  });
  const details = vi.fn(async () => movie);
  const search = createProwlarrDiscovery({
    archiveMovie,
    origin: 'http://127.0.0.1:19696',
    apiKey: 'b'.repeat(32),
    fetch,
    metadata: { details },
    backoff,
    now: () => now,
  });
  return {
    fetch,
    details,
    backoff,
    search,
    advance: (ms: number) => {
      now += ms;
    },
    run: () => search(603, new AbortController().signal),
  };
}

it('uses trusted identity and header-only authenticated bounded GETs, without fetching source URLs', async () => {
  const h = setup([
    { ...release, downloadUrl: 'http://private.invalid/', magnetUrl: 'magnet:?private', files: 3 },
  ]);
  expect(await h.run()).toMatchObject({
    state: 'sources_found',
    candidates: [{ reference: release.infoHash, expectedBytes: 100 }],
  });
  expect(h.details).toHaveBeenCalledExactlyOnceWith('movie', 603, expect.any(AbortSignal));
  expect(h.fetch.mock.calls.map(([url]) => url)).toEqual([
    'http://127.0.0.1:19696/api/v1/indexer',
    'http://127.0.0.1:19696/api/v1/indexerstatus',
    'http://127.0.0.1:19696/api/v1/search?type=search&query=A+film+%26+x%3D%3F&categories=2000&indexerIds=1&limit=100',
    'http://127.0.0.1:19696/api/v1/indexerstatus',
  ]);
  for (const [, options] of h.fetch.mock.calls)
    expect(options).toMatchObject({
      method: 'GET',
      redirect: 'error',
      headers: { 'X-Api-Key': 'b'.repeat(32), accept: 'application/json' },
    });
});

it.each([
  { imdbId: 0 },
  { imdbId: 999 },
  { tmdbId: 99 },
  { protocol: 'usenet' },
  { seeders: 0 },
  { categories: [] },
  { categories: [{ id: 5000 }] },
  { indexerId: 2 },
  { infoHash: null },
  { infoHash: '' },
  { infoHash: 'bad' },
  { guid: `magnet:?xt=urn:btih:${'c'.repeat(40)}` },
])('does not accept an unrelated or unidentified candidate %j', async (fields) => {
  expect(await setup([{ ...release, ...fields }]).run()).toEqual({
    state: 'inconclusive',
    candidates: [],
  });
});

it.each([
  {},
  [null],
  [{ ...release, seeders: -1 }],
  [{ ...release, size: 0 }],
  [{ ...release, size: 1.5 }],
  [{ ...release, imdbId: 'tt0133093' }],
  Array(101).fill(release),
])('contains malformed or oversized indexer payload %#', async (payload) => {
  const h = setup(payload);
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.backoff.deferred(1)).toBe(true);
});

it.each([
  { imdbId: undefined },
  { imdbId: null },
  { imdbId: 'PRIVATE' },
  { imdbId: 'tt0000000' },
  { title: ' ' },
])('does not search without usable metadata %j', async (fields) => {
  const h = setup();
  h.details.mockResolvedValue({ ...movie, ...fields });
  expect(await h.run()).toEqual({ state: 'unsupported', candidates: [] });
  expect(h.fetch).not.toHaveBeenCalled();
});

it('refuses mismatched metadata before source IO', async () => {
  const h = setup();
  h.details.mockResolvedValue({ ...movie, id: 99 });
  await expect(h.run()).rejects.toThrow(/^discovery upstream unavailable$/);
  expect(h.fetch).not.toHaveBeenCalled();
});

it('retains healthy-indexer candidates and persists only the failed indexer backoff', async () => {
  const h = setup([], [1, 2]);
  h.fetch.mockImplementation(async (input) => {
    const url = new URL(String(input));
    if (url.pathname.endsWith('/indexer'))
      return Response.json([1, 2].map((id) => ({ id, enable: true, protocol: 'torrent' })));
    if (url.pathname.endsWith('/indexerstatus')) return Response.json([]);
    return url.searchParams.get('indexerIds') === '1'
      ? new Response('PRIVATE', { status: 429, headers: { 'retry-after': '120' } })
      : Response.json([{ ...release, indexerId: 2 }]);
  });
  expect(await h.run()).toMatchObject({ state: 'sources_found', candidates: [{ indexerId: 2 }] });
  expect(h.backoff.deferred(1)).toBe(true);
  expect(h.backoff.deferred(2)).toBe(false);
  h.fetch.mockClear();
  await h.run();
  expect(h.fetch.mock.calls.filter(([url]) => String(url).includes('indexerIds=1'))).toHaveLength(
    0,
  );
  expect(h.fetch.mock.calls.filter(([url]) => String(url).includes('indexerIds=2'))).toHaveLength(
    1,
  );
  h.advance(120_000);
  expect(h.backoff.deferred(1)).toBe(false);
});

it('deduplicates hashes across indexers, retains the highest peer count and rejects conflicting sizes', async () => {
  const h = setup([], [1, 2]);
  h.fetch.mockImplementation(async (input) => {
    const url = new URL(String(input));
    if (url.pathname.endsWith('/indexer'))
      return Response.json([1, 2].map((id) => ({ id, enable: true, protocol: 'torrent' })));
    if (url.pathname.endsWith('/indexerstatus')) return Response.json([]);
    const indexerId = Number(url.searchParams.get('indexerIds'));
    return Response.json([
      { ...release, indexerId, seeders: indexerId * 10 },
      { ...release, indexerId, infoHash: 'c'.repeat(40), size: indexerId * 100 },
    ]);
  });
  expect((await h.run()).candidates).toEqual([
    {
      reference: release.infoHash,
      indexerId: 2,
      expectedBytes: 100,
      seeders: 20,
      originalLanguage: null,
    },
  ]);
});

it('drops a masked failure even when search returned 200 and matching candidates', async () => {
  const h = setup();
  let statuses = 0;
  h.fetch.mockImplementation(async (input) => {
    const path = new URL(String(input)).pathname;
    if (path.endsWith('/indexer'))
      return Response.json([{ id: 1, enable: true, protocol: 'torrent' }]);
    if (path.endsWith('/indexerstatus'))
      return Response.json(
        ++statuses === 1 ? [] : [{ indexerId: 1, disabledTill: '2026-11-27T12:05:00Z' }],
      );
    return Response.json([release]);
  });
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.backoff.deferred(1)).toBe(true);
});

it('skips blocked indexers before searching and preserves empty results as inconclusive', async () => {
  const h = setup([]);
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.backoff.deferred(1)).toBe(true);
  h.fetch.mockClear();
  await h.run();
  expect(h.fetch).toHaveBeenCalledTimes(1);
});

it('never performs source IO after an already aborted request or cancelled metadata lookup', async () => {
  const h = setup();
  const abort = new AbortController();
  abort.abort();
  await expect(h.search(603, abort.signal)).rejects.toThrow();
  expect(h.details).not.toHaveBeenCalled();
  const during = new AbortController();
  h.details.mockImplementation(async () => {
    during.abort();
    return movie;
  });
  await expect(h.search(603, during.signal)).rejects.toThrow();
  expect(h.fetch).not.toHaveBeenCalled();
});

it('bounds inventory reads and pauses only the inventory endpoint on failure', async () => {
  const h = setup();
  h.fetch.mockResolvedValue(
    Response.json(Array(1001).fill({ id: 1, enable: true, protocol: 'torrent' })),
  );
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.backoff.deferred(0)).toBe(true);
  h.fetch.mockClear();
  await h.run();
  expect(h.fetch).not.toHaveBeenCalled();
});

it('ignores disabled and non-torrent indexers and caps a search at 16 enabled indexers', async () => {
  const h = setup([], []);
  h.fetch.mockImplementation(async (input) => {
    const url = new URL(String(input));
    if (url.pathname.endsWith('/indexer'))
      return Response.json([
        { id: 1, enable: false, protocol: 'torrent' },
        { id: 2, enable: true, protocol: 'usenet' },
        ...Array.from({ length: 17 }, (_, i) => ({ id: i + 3, enable: true, protocol: 'torrent' })),
      ]);
    return Response.json([]);
  });
  await h.run();
  expect(
    h.fetch.mock.calls
      .map(([input]) => new URL(String(input)))
      .filter((url) => url.pathname.endsWith('/search'))
      .map((url) => Number(url.searchParams.get('indexerIds'))),
  ).toEqual(Array.from({ length: 16 }, (_, i) => i + 3));
});

it('persists only the supported key-free proxy locator and exposes only public source status', async () => {
  const h = setup([
    {
      ...release,
      downloadUrl:
        'http://127.0.0.1:19696/1/download?apikey=' +
        'b'.repeat(32) +
        '&link=opaque_token&file=A+film',
    },
  ]);
  const coordinator = new MovieSourceSearch(h.backoff, h.search);
  const result = await coordinator.search(603);
  expect(h.backoff.candidates(603)).toMatchObject([
    { metainfoPath: '/1/download?link=opaque_token&file=A+film' },
  ]);
  expect(JSON.stringify(h.backoff.candidates(603))).not.toContain('apikey');
  expect(JSON.stringify(h.backoff.candidates(603))).not.toContain('b'.repeat(32));
  expect(result).toMatchObject({ state: 'sources_found', candidateCount: 1 });
  expect(JSON.stringify(result)).not.toContain('opaque_token');
  expect(JSON.stringify(result)).not.toContain('download');
});

const mapping = {
  tmdbId: 603,
  imdbId: 'tt0133093',
  identifier: 'film_fixture',
  indexerId: 1,
  searchTitle: 'Original film',
  infoHash: release.infoHash,
  payloadBytes: 77,
  filename: 'film.mp4',
};
const archiveRelease = {
  ...release,
  infoUrl: 'https://archive.org/details/film_fixture',
  imdbId: 0,
  tmdbId: 0,
  infoHash: null,
  downloadUrl: 'http://127.0.0.1:19696/1/download?link=opaque&file=film.torrent',
};

it('binds a torrent-only archive result to the verified payload instead of catalogue size', async () => {
  const h = setup([archiveRelease], [1, 2], mapping);
  expect(await h.run()).toMatchObject({
    state: 'sources_found',
    candidates: [
      {
        reference: mapping.infoHash,
        expectedBytes: 77,
        metainfoPath: '/1/download?link=opaque&file=film.torrent',
      },
    ],
  });
  const queries = h.fetch.mock.calls
    .map(([url]) => new URL(String(url)))
    .filter((url) => url.pathname.endsWith('/search'));
  expect(
    queries.map((url) => [url.searchParams.get('query'), url.searchParams.get('indexerIds')]),
  ).toEqual([['Original film', '1']]);
  expect((await setup([archiveRelease]).run()).candidates).toEqual([]);
});

it('uses the pinned identity for the literal empty hash emitted by torrent-only Prowlarr', async () => {
  const result = await setup([{ ...archiveRelease, infoHash: '' }], [1], mapping).run();
  expect(result).toMatchObject({
    state: 'sources_found',
    candidates: [{ reference: mapping.infoHash, expectedBytes: mapping.payloadBytes }],
  });
});

it.each([
  { infoUrl: 'https://archive.org/details/film_fixture2' },
  { infoUrl: 'https://archive.org.example/details/film_fixture' },
  { infoHash: 'b'.repeat(40) },
  { infoHash: 123 },
  { infoHash: ' ' },
  { infoHash: 'a'.repeat(129) },
  { tmdbId: 604 },
  { imdbId: 123 },
  { downloadUrl: null },
  { indexerId: 2 },
])('refuses mismatched archive evidence %j', async (change) => {
  expect((await setup([{ ...archiveRelease, ...change }], [1], mapping).run()).candidates).toEqual(
    [],
  );
});
