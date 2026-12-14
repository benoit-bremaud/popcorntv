import type { RetrievalServerConfig } from '../retrieval/server-config.js';
import { z } from 'zod';
import type { TmdbClient, TmdbTitleDetails } from '../metadata/tmdb-client.js';
import { createDiscoveryReader, DiscoveryUpstreamError } from './discovery-http.js';
import { captureProwlarrMetainfoPath } from './prowlarr-metainfo-path.js';
import type { SourceSearchRepository } from './source-search-repository.js';
import type { MovieSourceReader, SourceCandidate } from './source-search.js';

const indexersSchema = z
  .array(
    z.object({
      id: z.number().int().positive(),
      enable: z.boolean(),
      protocol: z.string().max(32),
    }),
  )
  .max(1000);

const statusesSchema = z
  .array(
    z.object({
      indexerId: z.number().int().positive(),
      disabledTill: z.iso.datetime({ offset: true }).nullable().optional(),
    }),
  )
  .max(1000);

// Search captures private locators but never fetches a source or grants retrieval authority.
const releasesSchema = z
  .array(
    z.object({
      infoUrl: z.unknown().optional(),
      guid: z.string().min(1).max(4096),
      downloadUrl: z.string().max(12_288).nullable().catch(null).optional(),
      indexerId: z.number().int().positive(),
      imdbId: z.number().int().nonnegative().max(9_999_999_999).default(0),
      tmdbId: z.number().int().nonnegative().max(2_147_483_647).default(0),
      protocol: z.string().max(32),
      size: z.number().int().positive().max(Number.MAX_SAFE_INTEGER),
      seeders: z.number().int().nonnegative(),
      // Torrent-only Cardigann returns an empty string. Malformed values must still conflict with a pin.
      infoHash: z
        .string()
        .max(128)
        .nullable()
        .transform((value) => (value === '' ? null : value))
        .catch('invalid')
        .optional(),
      categories: z.array(z.object({ id: z.number().int().nonnegative() })).max(100),
    }),
  )
  .max(100);

/** Search metadata identifies a title; it never attests to a source's file or audio contents. */
function candidateFrom(
  release: z.infer<typeof releasesSchema>[number],
  indexerId: number,
  movie: TmdbTitleDetails,
  configuration: {
    readonly origin: string;
    readonly apiKey: string;
    readonly archiveMovie?: RetrievalServerConfig['archiveMovie'];
  },
): SourceCandidate | undefined {
  const pin = configuration.archiveMovie;
  const archive = pin && pin.tmdbId === movie.id ? pin : undefined;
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
  const metainfoPath = release.downloadUrl
    ? captureProwlarrMetainfoPath(
        release.downloadUrl,
        indexerId,
        configuration.origin,
        configuration.apiKey,
      )
    : undefined;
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

/** Read-only search across individually isolated indexers; results remain unadmitted for #437. */
export function createProwlarrDiscovery(options: {
  readonly archiveMovie?: RetrievalServerConfig['archiveMovie'];
  readonly origin: string;
  readonly apiKey: string;
  readonly fetch: typeof globalThis.fetch;
  readonly metadata: Pick<TmdbClient, 'details'>;
  readonly backoff: Pick<SourceSearchRepository, 'deferred' | 'defer'>;
  readonly now?: () => number;
}): MovieSourceReader {
  const read = createDiscoveryReader({ ...options, apiVersion: 'v1' });
  const now = options.now ?? Date.now;

  /** Inspect status around every search: a 200/empty search can conceal an upstream error. */
  async function blocked(indexerId: number, signal: AbortSignal): Promise<boolean> {
    const rows = statusesSchema.parse(await read('indexerstatus', signal));
    const status = rows.find((row) => row.indexerId === indexerId);
    if (!status?.disabledTill || Date.parse(status.disabledTill) <= now()) return false;
    options.backoff.defer(indexerId, Date.parse(status.disabledTill) - now());
    return true;
  }

  return async (tmdbId, signal, onCandidates) => {
    signal.throwIfAborted();
    if (options.backoff.deferred(0)) return { state: 'inconclusive', candidates: [] };
    const movie = await options.metadata.details('movie', tmdbId, signal);
    signal.throwIfAborted();
    if (movie.id !== tmdbId) throw new DiscoveryUpstreamError();
    if (
      !movie.imdbId ||
      !/^tt\d{7,10}$/.test(movie.imdbId) ||
      !movie.title.trim() ||
      Number(movie.imdbId.slice(2)) === 0
    )
      return { state: 'unsupported', candidates: [] };
    let indexers: z.infer<typeof indexersSchema>;
    try {
      indexers = indexersSchema.parse(await read('indexer', signal));
    } catch (error) {
      // log: n/a — the route logs the categorical outcome; inventory backoff is persisted
      signal.throwIfAborted();
      options.backoff.defer(
        0,
        error instanceof DiscoveryUpstreamError ? error.retryAfterMs : 300_000,
      );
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
    function collect(releases: z.infer<typeof releasesSchema>, indexerId: number): void {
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
        const query = new URLSearchParams({
          type: 'search',
          query: archive?.searchTitle ?? movie.title,
          categories: '2000',
          indexerIds: String(indexerId),
          limit: '100',
        });
        const releases = releasesSchema.parse(await read(`search?${query}`, signal));
        if (await blocked(indexerId, signal)) return;
        collect(releases, indexerId);
        if (releases.length === 0) options.backoff.defer(indexerId, 60_000);
      } catch (error) {
        // log: n/a — the route logs the outcome; the failed indexer's backoff is persisted
        signal.throwIfAborted();
        options.backoff.defer(
          indexerId,
          error instanceof DiscoveryUpstreamError ? error.retryAfterMs : 300_000,
        );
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
