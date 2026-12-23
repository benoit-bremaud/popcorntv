import type { RetrievalServerConfig } from './server-config.js';
import type { FastifyBaseLogger } from 'fastify';
import type { AppDatabase } from '../db/index.js';
import { PreparationRequestRepository } from '../discover/preparation-request-repository.js';
import { SourceSearchRepository } from '../discover/source-search-repository.js';
import type { TmdbClient } from '../metadata/tmdb-client.js';
import { CompletedMovieInspector } from '../playback/completed-movie-inspector.js';
import { createVerifiedCaptionExtractor } from '../playback/verified-caption-extractor.js';
import { createVerifiedFfprobe } from '../playback/verified-ffprobe.js';
import type { CacheFiles } from './cache-files.js';
import { CacheRepository } from './cache-repository.js';
import { RetrievalCache } from './cache.js';
import type { CacheTransport } from './cache.js';
import { movieReservation, type MovieAllocationProfile } from './physical-reservation.js';
import { QbittorrentControl } from './qbittorrent-control.js';
import type {
  QbittorrentClientIdentity,
  QbittorrentControlTransport,
} from './qbittorrent-control.js';
import { QbittorrentRegistration } from './qbittorrent-registration.js';
import type { StoppedRegistrationTransport } from './qbittorrent-registration.js';
import { RateGrantRepository } from './rate-grant-repository.js';
import { RegistrationRepository } from './registration-repository.js';
import { MovieRetrievalEngine } from './source-engine.js';
import type { MovieRetrievalEngineOptions } from './source-engine.js';
import { MovieSourcePreparation } from './source-preparation.js';
import type { SelectedMetainfoReader } from './source-preparation.js';
import { MovieRetrievalTargetRepository } from './target-repository.js';

/** Qualified native/local edges are mandatory; discovery configuration alone enables nothing. */
export interface MovieRuntimeOptions {
  readonly db: AppDatabase;
  readonly files: CacheFiles;
  readonly client: QbittorrentClientIdentity;
  readonly metadata: Pick<TmdbClient, 'details'>;
  readonly register: StoppedRegistrationTransport;
  readonly control: QbittorrentControlTransport;
  readonly metainfo: SelectedMetainfoReader;
  readonly createPayload?: NonNullable<CacheTransport['createPayload']>;
  readonly retire: CacheTransport['retire'];
  readonly inventory: MovieRetrievalEngineOptions['inventory'];
  readonly relocate: MovieRetrievalEngineOptions['relocate'];
  readonly allocation: MovieAllocationProfile;
  readonly authorizedDemand: (targetId: string) => boolean;
  readonly archiveMovie?: NonNullable<RetrievalServerConfig['archiveMovie']>;
  readonly trackers: () => readonly string[];
  readonly localStatus: (
    tmdbId: number,
    signal: AbortSignal,
  ) => Promise<'needs_preparation' | 'already_playable' | 'unresolved'>;
  readonly ownerLimitBytes: number;
  readonly payloadRateCeilingBytesPerSecond: number;
  readonly ffprobePath: string;
  readonly ffmpegPath: string;
  readonly logger: Pick<FastifyBaseLogger, 'info' | 'warn'>;
  readonly now?: () => number;
}

/** Actual source → owned cache → native control → verified media/captions composition. */
export async function createMovieRuntime(options: MovieRuntimeOptions) {
  const allocation = Object.freeze({ ...options.allocation });
  const physicalReservation = movieReservation(
    options.files,
    options.client.storageId,
    options.ownerLimitBytes,
    allocation,
  );
  const now = options.now ?? Date.now;
  const targets = new MovieRetrievalTargetRepository(options.db);
  const plans = new RegistrationRepository(options.db, options.authorizedDemand, now);
  const registration = new QbittorrentRegistration(
    plans,
    options.register,
    options.client,
    options.trackers,
    (source) => options.authorizedDemand(source.targetId),
    options.logger,
    now,
    undefined,
    options.archiveMovie,
  );
  const sources = new MovieSourcePreparation(
    new SourceSearchRepository(options.db, now),
    targets,
    plans,
    registration,
    options.metainfo,
    options.logger,
  );
  const control = new QbittorrentControl(
    options.control,
    options.client,
    options.logger,
    now,
    undefined,
    options.files.readonlyPayloads ? 45_000 : undefined,
  );
  const repository = new CacheRepository(
    options.db,
    options.files,
    now,
    allocation.hardBytes,
    options.logger,
  );
  const cache = new RetrievalCache(
    repository,
    {
      async observe(transfer, signal) {
        const row = repository.list().find((item) => item.id === transfer.generationId);
        if (
          row?.attemptId !== transfer.attemptId ||
          row.backend !== transfer.backend ||
          row.upstreamReference !== transfer.upstreamReference ||
          !Number.isSafeInteger(row.reservedBytes) ||
          row.reservedBytes <
            physicalReservation({
              storageId: allocation.storageId,
              expectedBytes: row.expectedBytes,
            }) ||
          row.sourceId !== transfer.sourceId
        )
          return undefined;
        const result = await control.observe(
          {
            ...transfer,
            expectedBytes: row.expectedBytes,
            layoutFingerprint: row.layoutFingerprint,
          },
          signal,
        );
        return result.state === 'confirmed'
          ? {
              ...transfer,
              vpnReady: result.observation.vpnReady,
              layout: result.observation.layout,
              completedPieces: result.observation.completedPieces,
            }
          : undefined;
      },
      ...(options.createPayload ? { createPayload: options.createPayload } : {}),
      retire: options.retire,
    },
    options.logger,
    options.files.readonlyPayloads ? 30_000 : undefined,
  );
  const movies = new CompletedMovieInspector({
    cache,
    repository,
    files: options.files,
    control,
    metadata: options.metadata,
    probe: createVerifiedFfprobe(options.ffprobePath),
    captions: createVerifiedCaptionExtractor(options.ffmpegPath),
    logger: options.logger,
    now,
  });
  const preparation = new PreparationRequestRepository(options.db, {
    now: () => new Date(now()),
    hasAuthorizedTransientDemand: options.authorizedDemand,
  });
  const engine = new MovieRetrievalEngine({
    grants: new RateGrantRepository(
      options.db,
      options.authorizedDemand,
      options.payloadRateCeilingBytesPerSecond,
      now,
    ),
    client: options.client,
    registrations: plans,
    targets,
    repository,
    cache,
    control,
    inventory: options.inventory,
    physicalReservation,
    relocate: options.relocate,
    sources: {
      async prepare(targetId, tmdbId, signal) {
        const status = await options.localStatus(tmdbId, signal ?? new AbortController().signal);
        if (
          !preparation.resolveLocal(
            targetId,
            status,
            status === 'unresolved' ? undefined : new Date(now() + 60_000),
          )
        )
          return { state: 'refused' as const };
        return sources.prepare(targetId, tmdbId, signal);
      },
    },
    // Keep fetching the remaining pieces even when early captions allow playback.
    startupBytes: (binding) => Promise.resolve(binding.expectedBytes),
  });
  await engine.recover();
  return {
    engine,
    playback: { cache, repository, files: options.files, inspect: movies.inspect.bind(movies) },
    async drainMedia(): Promise<void> {
      await movies.drain();
    },
    async stop(): Promise<boolean> {
      await movies.stop();
      const source = await sources.drain();
      const client = await control.drain();
      const storage = await cache.stop();
      return source && client && storage;
    },
  };
}
