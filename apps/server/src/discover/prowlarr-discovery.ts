import type { RetrievalServerConfig } from '../retrieval/server-config.js';
import type { TmdbClient, TmdbTitleDetails } from '../metadata/tmdb-client.js';
import type {
  NativeSearchTransport,
  RelayedRelease,
} from '../retrieval/native-search-transport.js';
import type { SourceSearchRepository } from './source-search-repository.js';
import type { MovieSourceReader, SourceCandidate } from './source-search.js';

/** Engine answered "unavailable" (key expired, rate limited, tunnel changed): back off. */
class SearchUnavailable extends Error {
  constructor() {
    super('source search unavailable');
  }
}

/** Search metadata identifies a title; it never attests to a source's file or audio contents. */
function candidateFrom(
  release: RelayedRelease,
  indexerId: number,
  movie: TmdbTitleDetails,
  configuration: { readonly archiveMovie?: NonNullable<RetrievalServerConfig['archiveMovie']> },
): SourceCandidate | undefined {
  const pin = configuration.archiveMovie;
  const archive = pin?.tmdbId === movie.id ? pin : undefined;
  if (
    archive &&
    (indexerId !== archive.indexerId ||
      movie.imdbId !== archive.imdbId ||
      release.infoUrl !== 'https://archive.org/details/' + archive.identifier ||
      (release.imdbId !== 0 && release.imdbId !== Number(archive.imdbId.slice(2))) ||
      (release.infoHash != null && release.infoHash.toLowerCase() !== archive.infoHash))
  )
    return undefined;
  const hash = archive?.infoHash ?? release.infoHash;
  if (
    release.indexerId !== indexerId ||
    release.protocol !== 'torrent' ||
    release.seeders === 0 ||
    (!archive && release.imdbId !== Number(movie.imdbId?.slice(2))) ||
    (release.tmdbId !== 0 && release.tmdbId !== movie.id) ||
    !release.categories.some((category) => category.id >= 2000 && category.id < 3000) ||
    !hash ||
    !/^[a-f0-9]{40}$/i.test(hash)
  )
    return undefined;
  const reference = hash.toLowerCase();
  if (release.guid.startsWith('magnet:')) {
    const identities = URL.parse(release.guid)?.searchParams.getAll('xt') ?? [];
    if (identities.length !== 1 || identities[0]?.toLowerCase() !== `urn:btih:${reference}`)
      return undefined;
  }
  // The engine issues an opaque locator only for a torrent-body link on Prowlarr's own origin.
  const metainfoPath = release.locator;
  if (archive && !metainfoPath) return undefined;
  return {
    ...(metainfoPath === undefined ? {} : { metainfoPath }),
    reference,
    indexerId,
    expectedBytes: archive?.payloadBytes ?? release.size,
    seeders: release.seeders,
    originalLanguage: movie.originalLanguage ?? null,
  };
}

/** Read-only search relayed by the engine per isolated indexer; results remain unadmitted for #437. */
export function createProwlarrDiscovery(options: {
  readonly archiveMovie?: NonNullable<RetrievalServerConfig['archiveMovie']>;
  readonly transport: Pick<NativeSearchTransport, 'listIndexers' | 'search'>;
  readonly metadata: Pick<TmdbClient, 'details'>;
  readonly backoff: Pick<SourceSearchRepository, 'deferred' | 'defer'>;
  readonly now?: () => number;
}): MovieSourceReader {
  const now = options.now ?? Date.now;

  /** Inspect status around every search: a 200/empty search can conceal an upstream error. */
  async function blocked(indexerId: number, signal: AbortSignal): Promise<boolean> {
    const inventory = await options.transport.listIndexers(signal);
    if (!inventory) throw new SearchUnavailable();
    const status = inventory.statuses.find((row) => row.indexerId === indexerId);
    if (!status?.disabledTill || Date.parse(status.disabledTill) <= now()) return false;
    options.backoff.defer(indexerId, Date.parse(status.disabledTill) - now());
    return true;
  }

  return async (tmdbId, signal, onCandidates) => {
    signal.throwIfAborted();
    if (options.backoff.deferred(0)) return { state: 'inconclusive', candidates: [] };
    const movie = await options.metadata.details('movie', tmdbId, signal);
    signal.throwIfAborted();
    if (movie.id !== tmdbId) throw new Error('Metadata answered another title');
    if (
      !movie.imdbId ||
      !/^tt\d{7,10}$/.test(movie.imdbId) ||
      !movie.title.trim() ||
      Number(movie.imdbId.slice(2)) === 0
    )
      return { state: 'unsupported', candidates: [] };
    let indexers: readonly {
      readonly id: number;
      readonly enable: boolean;
      readonly protocol: string;
    }[];
    try {
      const inventory = await options.transport.listIndexers(signal);
      if (!inventory) throw new SearchUnavailable();
      indexers = inventory.indexers;
    } catch {
      // log: n/a — the route logs the categorical outcome; inventory backoff is persisted
      signal.throwIfAborted();
      options.backoff.defer(0, 300_000);
      return { state: 'inconclusive', candidates: [] };
    }
    const archive = options.archiveMovie?.tmdbId === tmdbId ? options.archiveMovie : undefined;
    const ids = [
      ...new Set(
        indexers
          .filter(
            (row) =>
              row.enable &&
              row.protocol === 'torrent' &&
              (!archive || row.id === archive.indexerId),
          )
          .map((row) => row.id),
      ),
    ]
      .sort((a, b) => a - b)
      .slice(0, 16);
    const candidates = new Map<string, SourceCandidate>();
    const conflicts = new Set<string>();
    function collect(releases: readonly RelayedRelease[], indexerId: number): void {
      for (const release of releases) {
        const candidate = candidateFrom(release, indexerId, movie, options);
        if (!candidate || conflicts.has(candidate.reference)) continue;
        const prior = candidates.get(candidate.reference);
        if (prior && prior.expectedBytes !== candidate.expectedBytes) {
          candidates.delete(candidate.reference);
          conflicts.add(candidate.reference);
          onCandidates?.([...candidates.values()]);
          continue;
        }
        if (!prior || candidate.seeders > prior.seeders)
          candidates.set(candidate.reference, candidate);
      }
      onCandidates?.([...candidates.values()]);
    }

    async function searchIndexer(indexerId: number): Promise<void> {
      signal.throwIfAborted();
      if (options.backoff.deferred(indexerId)) return;
      const deferOnDeadline = () => {
        if (signal.reason instanceof DOMException && signal.reason.name === 'TimeoutError')
          options.backoff.defer(indexerId, 300_000);
      };
      signal.addEventListener('abort', deferOnDeadline, { once: true });
      try {
        if (await blocked(indexerId, signal)) return;
        const releases = await options.transport.search(
          { indexerId, tmdbId, query: archive?.searchTitle ?? movie.title },
          signal,
        );
        if (!releases) throw new SearchUnavailable();
        if (await blocked(indexerId, signal)) return;
        collect(releases, indexerId);
        if (releases.length === 0) options.backoff.defer(indexerId, 60_000);
      } catch {
        // log: n/a — the route logs the outcome; the failed indexer's backoff is persisted
        signal.throwIfAborted();
        options.backoff.defer(indexerId, 300_000);
      } finally {
        signal.removeEventListener('abort', deferOnDeadline);
      }
    }
    // Serial recursion is bounded by the 16-indexer cap, including deferred indexers.
    async function searchAt(index: number): Promise<void> {
      const id = ids[index];
      if (id === undefined) return;
      await searchIndexer(id);
      await searchAt(index + 1);
    }
    await searchAt(0);
    const found = [...candidates.values()].sort(
      (a, b) => b.seeders - a.seeders || a.reference.localeCompare(b.reference),
    );
    return { state: found.length ? 'sources_found' : 'inconclusive', candidates: found };
  };
}
