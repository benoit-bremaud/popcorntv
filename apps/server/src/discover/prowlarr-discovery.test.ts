import { afterEach, expect, it, vi } from 'vitest';
import { openDatabase } from '../db/index.js';
import type { TmdbTitleDetails } from '../metadata/tmdb-client.js';
import type {
  NativeSearchTransport,
  ProwlarrIndexers,
  RelayedRelease,
} from '../retrieval/native-search-transport.js';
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
const LOCATOR = '0123456789abcdef0123456789abcdef';
const release: RelayedRelease = {
  guid: 'opaque-private-reference',
  indexerId: 1,
  imdbId: 133093,
  tmdbId: 603,
  protocol: 'torrent',
  size: 100,
  seeders: 12,
  infoHash: 'a'.repeat(40),
  infoUrl: null,
  categories: [{ id: 2000 }],
};
/** A relayed release with hostile or partial fields, as a later contract change could deliver. */
const variant = (fields: Record<string, unknown> = {}): RelayedRelease =>
  ({ ...release, ...fields }) as RelayedRelease;

const databases: ReturnType<typeof openDatabase>[] = [];
afterEach(() => {
  vi.restoreAllMocks();
  for (const db of databases.splice(0)) db.$client.close();
});

type Searcher = (indexerId: number) => readonly RelayedRelease[] | undefined | Error;

function setup(
  releases: readonly RelayedRelease[] = [release],
  ids: readonly number[] = [1],
  archiveMovie?: typeof mapping,
) {
  const db = openDatabase(':memory:');
  databases.push(db);
  let now = Date.parse('2026-11-27T12:00:00Z');
  const backoff = new SourceSearchRepository(db, () => now);
  let inventory: (call: number) => ProwlarrIndexers | undefined | Error = () => ({
    indexers: ids.map((id) => ({ id, enable: true, protocol: 'torrent' as const })),
    statuses: [],
  });
  let searcher: Searcher = () => releases;
  let calls = 0;
  // Like the real transport, a fake honours cancellation before answering.
  const listIndexers = vi.fn<NativeSearchTransport['listIndexers']>(async (signal) => {
    signal.throwIfAborted();
    const answer = inventory(++calls);
    if (answer instanceof Error) throw answer;
    return answer;
  });
  const searchIndexer = vi.fn<NativeSearchTransport['search']>(async ({ indexerId }, signal) => {
    signal.throwIfAborted();
    const answer = searcher(indexerId);
    if (answer instanceof Error) throw answer;
    return answer;
  });
  const details = vi.fn(async () => movie);
  const search = createProwlarrDiscovery({
    archiveMovie,
    transport: { listIndexers, search: searchIndexer },
    metadata: { details },
    backoff,
    now: () => now,
  });
  return {
    listIndexers,
    searchIndexer,
    details,
    backoff,
    search,
    inventory: (value: typeof inventory) => {
      inventory = value;
    },
    searcher: (value: Searcher) => {
      searcher = value;
    },
    searched: () => searchIndexer.mock.calls.map(([query]) => query.indexerId),
    advance: (ms: number) => {
      now += ms;
    },
    run: () => search(603, new AbortController().signal),
  };
}

const enabled = (id: number) => ({ id, enable: true, protocol: 'torrent' as const });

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
    h.searcher((indexerId) => {
      if (indexerId === 1) return [release];
      if (conflict && indexerId === 2)
        return [
          variant({ indexerId: 2, size: 200 }),
          ...(malformed ? [variant({ indexerId: 2, guid: 'magnet://[' })] : []),
        ];
      deadline.abort(new DOMException('synthetic deadline', 'TimeoutError'));
      return [];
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

it('relays the trusted title once and searches through the transport without any source URL', async () => {
  const h = setup([
    variant({ downloadUrl: 'http://private.invalid/', magnetUrl: 'magnet:?private', files: 3 }),
  ]);
  const result = await h.run();
  expect(result).toMatchObject({
    state: 'sources_found',
    candidates: [{ reference: release.infoHash, expectedBytes: 100 }],
  });
  expect(JSON.stringify(result)).not.toContain('private');
  expect(h.details).toHaveBeenCalledExactlyOnceWith('movie', 603, expect.any(AbortSignal));
  expect(h.searchIndexer).toHaveBeenCalledExactlyOnceWith(
    { indexerId: 1, tmdbId: 603, query: 'A film & x=?' },
    expect.any(AbortSignal),
  );
  // Inventory, then the status check before and after the search of the one indexer.
  expect(h.listIndexers).toHaveBeenCalledTimes(3);
});

it.each([
  { imdbId: 0 },
  { imdbId: 999 },
  { tmdbId: 99 },
  { protocol: 'other' },
  { seeders: 0 },
  { categories: [] },
  { categories: [{ id: 5000 }] },
  { indexerId: 2 },
  { infoHash: null },
  { infoHash: '' },
  { infoHash: 'bad' },
  { guid: `magnet:?xt=urn:btih:${'c'.repeat(40)}` },
  { guid: `magnet:?xt=urn:btih:${'a'.repeat(40)}&xt=urn:btih:${'a'.repeat(40)}` },
])('does not accept an unrelated or unidentified candidate %j', async (fields) => {
  expect(await setup([variant(fields)]).run()).toEqual({
    state: 'inconclusive',
    candidates: [],
  });
});

it('accepts a magnet guid that names the same hash, in any letter case', async () => {
  const h = setup([
    variant({ guid: `magnet:?xt=urn:btih:${'A'.repeat(40)}`, infoHash: 'A'.repeat(40) }),
  ]);
  expect(await h.run()).toMatchObject({
    state: 'sources_found',
    candidates: [{ reference: 'a'.repeat(40) }],
  });
});

it('passes the engine locator through as the opaque metainfoPath and never invents one', async () => {
  const h = setup([
    variant({ locator: LOCATOR }),
    variant({ infoHash: 'b'.repeat(40), seeders: 3 }),
  ]);
  const { candidates } = await h.run();
  expect(candidates).toHaveLength(2);
  expect(candidates[0]).toMatchObject({ reference: 'a'.repeat(40), metainfoPath: LOCATOR });
  expect(candidates[1]).toMatchObject({ reference: 'b'.repeat(40) });
  expect(candidates[1]).not.toHaveProperty('metainfoPath');
});

it('persists only the locator and exposes only public source status', async () => {
  const h = setup([variant({ locator: LOCATOR })]);
  const result = await new MovieSourceSearch(h.backoff, h.search).search(603);
  expect(h.backoff.candidates(603)).toMatchObject([{ metainfoPath: LOCATOR }]);
  expect(result).toMatchObject({ state: 'sources_found', candidateCount: 1 });
  expect(JSON.stringify(result)).not.toContain(LOCATOR);
  expect(JSON.stringify(result)).not.toContain('download');
});

it.each([
  ['an unavailable inventory', () => undefined],
  ['a failed inventory', () => new Error('Private native response invalid')],
])('pauses only the inventory on %s and then performs no IO', async (_name, answer) => {
  const h = setup();
  h.inventory(answer);
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.searchIndexer).not.toHaveBeenCalled();
  expect(h.backoff.deferred(0)).toBe(true);
  expect(h.backoff.deferred(1)).toBe(false);
  h.listIndexers.mockClear();
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.listIndexers).not.toHaveBeenCalled();
  h.advance(300_000);
  expect(h.backoff.deferred(0)).toBe(false);
});

it('backs off an indexer for five minutes when the engine says unavailable', async () => {
  const h = setup();
  h.searcher(() => undefined);
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.backoff.deferred(1)).toBe(true);
  h.advance(299_999);
  expect(h.backoff.deferred(1)).toBe(true);
  h.advance(1);
  expect(h.backoff.deferred(1)).toBe(false);
});

it.each([
  ['a failed search', 'search'],
  ['an unavailable status check before the search', 'before'],
  ['an unavailable status check after the search', 'after'],
] as const)('contains %s as that indexer backoff only', async (_name, where) => {
  const h = setup([release], [1, 2]);
  h.inventory((call) => {
    const unavailable = where === 'before' ? call === 2 : where === 'after' ? call === 3 : false;
    return unavailable ? undefined : { indexers: [enabled(1), enabled(2)], statuses: [] };
  });
  h.searcher((indexerId) =>
    indexerId === 1 && where === 'search'
      ? new Error('Private native search busy')
      : [variant({ indexerId })],
  );
  const result = await h.run();
  expect(h.backoff.deferred(1)).toBe(true);
  expect(h.backoff.deferred(2)).toBe(false);
  expect(result.candidates.map((candidate) => candidate.indexerId)).toEqual([2]);
});

it('retains healthy-indexer candidates and skips the paused indexer on the next run', async () => {
  const h = setup([], [1, 2]);
  h.searcher((indexerId) =>
    indexerId === 1 ? new Error('Private native control unconfirmed') : [variant({ indexerId })],
  );
  expect(await h.run()).toMatchObject({ state: 'sources_found', candidates: [{ indexerId: 2 }] });
  expect(h.backoff.deferred(1)).toBe(true);
  expect(h.backoff.deferred(2)).toBe(false);
  h.searchIndexer.mockClear();
  await h.run();
  expect(h.searched()).toEqual([2]);
  h.advance(300_000);
  expect(h.backoff.deferred(1)).toBe(false);
});

it('deduplicates hashes across indexers, retains the highest peer count and rejects conflicting sizes', async () => {
  const h = setup([], [1, 2]);
  h.searcher((indexerId) => [
    variant({ indexerId, seeders: indexerId * 10 }),
    variant({ indexerId, infoHash: 'c'.repeat(40), size: indexerId * 100 }),
  ]);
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

it('keeps the first copy of a hash when a later indexer reports fewer or equal peers', async () => {
  const h = setup([], [1, 2]);
  h.searcher((indexerId) => [
    variant({
      indexerId,
      seeders: indexerId === 1 ? 30 : 5,
      locator: indexerId === 1 ? LOCATOR : undefined,
    }),
  ]);
  expect((await h.run()).candidates).toEqual([
    {
      reference: release.infoHash,
      indexerId: 1,
      expectedBytes: 100,
      seeders: 30,
      originalLanguage: null,
      metainfoPath: LOCATOR,
    },
  ]);
});

it('ranks candidates by seeders, then by reference', async () => {
  const h = setup([
    variant({ infoHash: 'd'.repeat(40), seeders: 5 }),
    variant({ infoHash: 'b'.repeat(40), seeders: 5 }),
    variant({ infoHash: 'c'.repeat(40), seeders: 50 }),
  ]);
  expect((await h.run()).candidates.map((candidate) => candidate.reference)).toEqual([
    'c'.repeat(40),
    'b'.repeat(40),
    'd'.repeat(40),
  ]);
});

it('streams the running candidate set to the caller after every indexer', async () => {
  const h = setup([], [1, 2]);
  h.searcher((indexerId) => [variant({ indexerId, infoHash: String(indexerId).repeat(40) })]);
  const seen: number[] = [];
  await h.search(603, new AbortController().signal, (candidates) => seen.push(candidates.length));
  expect(seen).toEqual([1, 2]);
});

it('drops a masked failure even when search returned results and matching candidates', async () => {
  const h = setup();
  h.inventory((call) => ({
    indexers: [enabled(1)],
    statuses: call === 3 ? [{ indexerId: 1, disabledTill: '2026-11-27T12:05:00Z' }] : [],
  }));
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.backoff.deferred(1)).toBe(true);
  h.advance(300_000);
  expect(h.backoff.deferred(1)).toBe(false);
});

it('never searches an indexer whose disabledTill is still in the future, and searches past ones', async () => {
  const h = setup();
  const statuses = (disabledTill: string | null) => ({
    indexers: [enabled(1)],
    statuses: [{ indexerId: 1, disabledTill }],
  });
  h.inventory(() => statuses('2026-11-27T12:10:00Z'));
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.searchIndexer).not.toHaveBeenCalled();
  expect(h.backoff.deferred(1)).toBe(true);
  h.advance(600_000);
  h.inventory(() => statuses('2026-11-27T12:10:00Z'));
  expect((await h.run()).state).toBe('sources_found');
  expect(h.searchIndexer).toHaveBeenCalledTimes(1);
});

it('ignores a status row that belongs to another indexer', async () => {
  const h = setup([release], [1, 2]);
  h.inventory(() => ({
    indexers: [enabled(1), enabled(2)],
    statuses: [{ indexerId: 2, disabledTill: '2026-11-27T13:00:00Z' }],
  }));
  expect((await h.run()).state).toBe('sources_found');
  expect(h.searched()).toEqual([1]);
  expect(h.backoff.deferred(2)).toBe(true);
});

it('preserves an empty result as inconclusive and skips the paused indexer next time', async () => {
  const h = setup([]);
  expect(await h.run()).toEqual({ state: 'inconclusive', candidates: [] });
  expect(h.backoff.deferred(1)).toBe(true);
  h.advance(59_999);
  expect(h.backoff.deferred(1)).toBe(true);
  h.searchIndexer.mockClear();
  h.listIndexers.mockClear();
  await h.run();
  expect(h.searchIndexer).not.toHaveBeenCalled();
  expect(h.listIndexers).toHaveBeenCalledTimes(1);
  h.advance(1);
  expect(h.backoff.deferred(1)).toBe(false);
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
  expect(h.listIndexers).not.toHaveBeenCalled();
  expect(h.searchIndexer).not.toHaveBeenCalled();
});

it('refuses mismatched metadata before source IO', async () => {
  const h = setup();
  h.details.mockResolvedValue({ ...movie, id: 99 });
  await expect(h.run()).rejects.toThrow('Metadata answered another title');
  expect(h.listIndexers).not.toHaveBeenCalled();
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
  expect(h.listIndexers).not.toHaveBeenCalled();
  expect(h.searchIndexer).not.toHaveBeenCalled();
});

it('rethrows a cancellation instead of recording it as an indexer failure', async () => {
  const h = setup();
  const during = new AbortController();
  h.searcher(() => {
    during.abort(new Error('caller left'));
    return [release];
  });
  await expect(h.search(603, during.signal)).rejects.toThrow('caller left');
  expect(h.backoff.deferred(1)).toBe(false);
});

it('ignores disabled and non-torrent indexers, sorts, deduplicates and caps a search at 16', async () => {
  const h = setup([], []);
  h.inventory(() => ({
    indexers: [
      { id: 1, enable: false, protocol: 'torrent' },
      { id: 2, enable: true, protocol: 'other' },
      ...Array.from({ length: 17 }, (_, i) => enabled(20 - i)),
      enabled(10),
    ],
    statuses: [],
  }));
  await h.run();
  expect(h.searched()).toEqual(Array.from({ length: 16 }, (_, i) => i + 4));
});

const mapping = {
  tmdbId: 603,
  imdbId: 'tt0133093',
  identifier: 'film_fixture',
  indexerId: 1,
  searchTitle: 'Original film',
  infoHash: release.infoHash as string,
  payloadBytes: 77,
  filename: 'film.mp4',
};
const archiveRelease = variant({
  infoUrl: 'https://archive.org/details/film_fixture',
  imdbId: 0,
  tmdbId: 0,
  infoHash: null,
  locator: LOCATOR,
});

it('binds a torrent-only archive result to the verified payload instead of catalogue size', async () => {
  const h = setup([archiveRelease], [1, 2], mapping);
  expect(await h.run()).toMatchObject({
    state: 'sources_found',
    candidates: [{ reference: mapping.infoHash, expectedBytes: 77, metainfoPath: LOCATOR }],
  });
  expect(h.searchIndexer).toHaveBeenCalledExactlyOnceWith(
    { indexerId: 1, tmdbId: 603, query: 'Original film' },
    expect.any(AbortSignal),
  );
  expect((await setup([archiveRelease]).run()).candidates).toEqual([]);
});

it('drops an archive candidate that carries no engine locator', async () => {
  const withoutLocator = variant(
    Object.fromEntries(Object.entries(archiveRelease).filter(([field]) => field !== 'locator')),
  );
  expect((await setup([withoutLocator], [1], mapping).run()).candidates).toEqual([]);
  expect(
    (await setup([variant({ ...archiveRelease, locator: undefined })], [1], mapping).run())
      .candidates,
  ).toEqual([]);
});

it('keeps a non-archive title unaffected by an archive pin for another film', async () => {
  const h = setup([release], [1, 2], { ...mapping, tmdbId: 604 });
  expect((await h.run()).state).toBe('sources_found');
  expect(h.searched()).toEqual([1, 2]);
});

it.each([
  { infoUrl: 'https://archive.org/details/film_fixture2' },
  { infoUrl: 'https://archive.org.example/details/film_fixture' },
  { infoUrl: null },
  { infoHash: 'b'.repeat(40) },
  { infoHash: ' ' },
  { infoHash: 'a'.repeat(129) },
  { tmdbId: 604 },
  { imdbId: 123 },
  { indexerId: 2 },
])('refuses mismatched archive evidence %j', async (change) => {
  expect(
    (await setup([variant({ ...archiveRelease, ...change })], [1, 2], mapping).run()).candidates,
  ).toEqual([]);
});

it('refuses an archive pin whose imdb id differs from the trusted metadata', async () => {
  const h = setup([archiveRelease], [1], { ...mapping, imdbId: 'tt0000001' });
  expect((await h.run()).candidates).toEqual([]);
});
