import type { FastifyBaseLogger } from 'fastify';
import type { AppOptions } from '../app.js';
import type { MovieSourceSearch } from '../discover/source-search.js';
import { SourceSearchRepository } from '../discover/source-search-repository.js';
import { WishlistRepository } from '../discover/wishlist-repository.js';
import { LibraryRepository } from '../library/repository.js';
import { confinedPath } from '../playback/routes.js';
import { ProfileRepository } from '../profiles/repository.js';
import { openCacheFiles } from './cache-files.js';
import { createMovieRuntime } from './movie-runtime.js';
import { createNativeMovieTransports } from './native-control-transport.js';
import { createProwlarrMetainfoReader } from './prowlarr-metainfo-reader.js';
import { DEFAULT_SCHEDULER_SETTINGS } from './scheduler.js';
import type { RetrievalServerConfig } from './server-config.js';

export type ServerRetrieval = RetrievalServerConfig & {
  readonly ffmpegPath: string;
  readonly ffprobePath: string;
};

/** The server owns cache handles until all scheduler and media work has drained. */
export async function startMovieRetrieval(
  config: ServerRetrieval,
  options: AppOptions,
  search: MovieSourceSearch | null,
  logger: FastifyBaseLogger,
  authorizedDemand: (id: string) => boolean,
): Promise<NonNullable<AppOptions['retrieval']>> {
  const { db, tmdb, prowlarr } = options;
  if (!tmdb || !prowlarr || !search)
    throw new Error('Movie retrieval requires metadata and discovery');
  const profiles = new ProfileRepository(db);
  const library = new LibraryRepository(db);
  const wishlist = new WishlistRepository(db);
  const native = createNativeMovieTransports({
    socketPath: config.socketPath,
    client: config.client,
    credential: { ...config.credential, key: Buffer.from(config.credential.key, 'hex') },
  });
  const metainfo = createProwlarrMetainfoReader({
    ...prowlarr,
    apiKeyExpiresAtMs: config.apiKeyExpiresAtMs,
    metadataRateBytesPerSecond: config.metadataRateBytesPerSecond,
    repository: new SourceSearchRepository(db),
    async observe(selection, signal) {
      // Cached discovery can predate an operator mapping change.
      const pin = config.archiveMovie;
      if (
        pin &&
        selection.tmdbId === pin.tmdbId &&
        (selection.indexerId !== pin.indexerId ||
          selection.reference !== pin.infoHash ||
          selection.expectedBytes !== pin.payloadBytes)
      )
        return undefined;
      const proof = await native.observeSource(selection, signal);
      return proof?.policyFingerprint === config.sourcePolicyFingerprint ? proof : undefined;
    },
  });
  const settings = {
    ...DEFAULT_SCHEDULER_SETTINGS,
    linkBytesPerSecond: config.linkBytesPerSecond,
    maxConcurrent: 1,
  };
  const ceiling = Math.floor((settings.linkBytesPerSecond * settings.bandwidthPercent) / 100);
  const files = openCacheFiles(
    config.cacheRoot,
    options.mediaRoot,
    config.provisioningAllowanceBytes,
    config,
  );
  let movie: Awaited<ReturnType<typeof createMovieRuntime>> | undefined;
  try {
    const runtime = await createMovieRuntime({
      ...native,
      files,
      db,
      logger,
      metadata: tmdb,
      metainfo,
      client: config.client,
      allocation: { ...config.allocation, storageId: config.client.storageId },
      ownerLimitBytes: config.ownerLimitBytes,
      payloadRateCeilingBytesPerSecond: ceiling,
      ffmpegPath: config.ffmpegPath,
      ffprobePath: config.ffprobePath,
      authorizedDemand,
      trackers: () => config.trackers,
      archiveMovie: config.archiveMovie,
      async localStatus(tmdbId, signal) {
        signal.throwIfAborted();
        const match = wishlist.withMediaIds([{ kind: 'movie', tmdbId }])[0];
        if (!match) return 'unresolved';
        if (match.mediaId) {
          const stored = library.findMediaFile(match.mediaId);
          if (!stored) return 'unresolved';
          const path = await confinedPath(stored.filePath, stored.rootPath, options.mediaRoot);
          if (!path) return 'unresolved';
          const result = await options.probe(path);
          signal.throwIfAborted();
          return result.streams.some((stream) => stream.type === 'video')
            ? 'already_playable'
            : 'unresolved';
        }
        await search.search(tmdbId);
        signal.throwIfAborted();
        return wishlist.withMediaIds([{ kind: 'movie', tmdbId }])[0]?.mediaId === null
          ? 'needs_preparation'
          : 'unresolved';
      },
    });
    movie = runtime;
    await runtime.engine.inspect(AbortSignal.timeout(10000));
    return {
      engine: runtime.engine,
      playback: runtime.playback,
      settings,
      authorize({ accountId, profileId }) {
        const allowed = config.adultProfiles.find(
          (p) => p.accountId === accountId && p.profileId === profileId,
        );
        return allowed && profiles.exists(accountId, profileId)
          ? { adult: true, group: allowed.group }
          : undefined;
      },
      async stop() {
        const drained = await runtime.stop();
        if (drained) files.close();
        return drained;
      },
    };
  } catch {
    if (!movie || (await movie.stop())) files.close();
    throw new Error('Movie retrieval startup unconfirmed');
  }
}
