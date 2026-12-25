import { join } from 'node:path';
import rateLimit from '@fastify/rate-limit';
import Fastify from 'fastify';
import type { FastifyError, FastifyInstance, FastifyRequest } from 'fastify';
import type {
  ApiError,
  HealthResponse,
  Library,
  VersionResponse,
  WatchProviders,
} from '@popcorntv/shared';
import { apiError } from './http.js';
import { EventRepository } from './auth/event-repository.js';
import { OneLinePerRequest, registerRequestLog } from './logging.js';
import type { LoggerOptions } from './logging.js';
import { Argon2Hasher, HasherBusyError } from './auth/hasher.js';
import type { Hasher } from './auth/hasher.js';
import { cookiePolicy, registerAuthHook } from './auth/hook.js';
import { clientKey, LoginLimiter } from './auth/limiter.js';
import { registerAuthRoutes } from './auth/routes.js';
import { SessionRepository } from './auth/session-repository.js';
import { SetupToken } from './auth/setup-token.js';
import { TokenRepository } from './auth/token-repository.js';
import { UserRepository } from './auth/user-repository.js';
import { registerUserRoutes } from './auth/user-routes.js';
import type { AppDatabase } from './db/index.js';
import type { Prober } from './library/ffprobe.js';
import type { KeyframeProbe } from './playback/keyframe-probe.js';
import { LibraryRepository } from './library/repository.js';
import { LibraryLock } from './library/lock.js';
import { registerLibraryRoutes, scanLibrary } from './library/routes.js';
import { startScanSchedule } from './library/scheduler.js';
import { LibraryScanner } from './library/scanner.js';
import { ArtworkCache } from './metadata/artwork-cache.js';
import { MetadataRepository } from './metadata/repository.js';
import { startAvailabilityCheck } from './discover/availability-check.js';
import { MyProviderRepository } from './discover/my-provider-repository.js';
import { NotificationRepository } from './discover/notification-repository.js';
import { registerNotificationRoutes } from './discover/notification-routes.js';
import { TitleLinkRepository } from './discover/title-link-repository.js';
import { registerTitleLinkRoutes } from './discover/title-link-routes.js';
import {
  PROVIDERS_MAX,
  PROVIDERS_TTL_MS,
  registerDiscoverRoutes,
  freshWatchProvidersOf,
} from './discover/routes.js';
import { StaleCache } from './discover/stale-cache.js';
import { WishlistRepository } from './discover/wishlist-repository.js';
import { SourceSearchRepository } from './discover/source-search-repository.js';
import { MovieSourceSearch } from './discover/source-search.js';
import { createProwlarrDiscovery } from './discover/prowlarr-discovery.js';
import type { NativeSearchTransport } from './retrieval/native-search-transport.js';
import { registerSourceSearchRoutes } from './discover/source-search-routes.js';
import type { RetrievalOffReason, RetrievalStartStep } from './retrieval/server-config.js';
import { startMovieRetrieval, type ServerRetrieval } from './retrieval/server-runtime.js';
import { RetrievalScheduler, startRetrievalScheduler } from './retrieval/scheduler.js';
import type {
  SchedulerEngine,
  SchedulerPrincipal,
  RetrievalAccountPolicy,
  SchedulerSettings,
} from './retrieval/scheduler.js';
import { registerRetrievalSchedulerRoutes } from './retrieval/scheduler-routes.js';
import { MovieRetrievalTargetRepository } from './retrieval/target-repository.js';
import { RetrievedMoviePlayback } from './playback/retrieved-movie-playback.js';
import type { RetrievedMoviePlaybackOptions } from './playback/retrieved-movie-playback.js';
import { RetrievedMovieRepository } from './playback/retrieved-movie-repository.js';
import { registerRetrievedMovieRoutes } from './playback/retrieved-movie-routes.js';
import { registerMetadataRoutes } from './metadata/routes.js';
import { MetadataService } from './metadata/service.js';
import { ProgressRepository } from './progress/repository.js';
import { registerProgressRoutes } from './progress/routes.js';
import { ProfileRepository } from './profiles/repository.js';
import { registerProfileRoutes } from './profiles/routes.js';
import { registerPlaybackRoutes } from './playback/routes.js';
import { SessionManager } from './playback/session-manager.js';
import { registerSessionRoutes } from './playback/session-routes.js';
import { SubtitleExtractor } from './playback/subtitle-extractor.js';
import { registerSubtitleRoutes } from './playback/subtitle-routes.js';
import type { Transcoder } from './playback/transcoder.js';
import type { TmdbClient } from './metadata/tmdb-client.js';

/**
 * Sent on every response: no MIME sniffing, no referrer leak, no cross-origin loading (CORP).
 * CORP `same-origin` requires the web build to be served from the API's origin (the Vite
 * proxy in dev, the reverse proxy in production), or `<video>`, `<img>` and hls.js loads break.
 */
const SECURITY_HEADERS = {
  'x-content-type-options': 'nosniff',
  'referrer-policy': 'no-referrer',
  'cross-origin-resource-policy': 'same-origin',
} as const;

/** Everything `buildApp` needs; `index.ts` fills it from the config, tests from fakes. */
export interface AppOptions {
  /** Enabled only with an owned, qualified engine and an explicit adult/profile policy. */
  readonly retrievalConfig?: ServerRetrieval | null;
  /** Retrieval was enabled but its configuration is unusable: the library starts without it (#579). */
  readonly retrievalOff?: RetrievalOffReason | null;
  readonly retrieval?: {
    readonly playback?: RetrievedMoviePlaybackOptions;
    readonly engine: SchedulerEngine;
    readonly authorize: (principal: SchedulerPrincipal) => RetrievalAccountPolicy | undefined;
    readonly settings?: SchedulerSettings;
    readonly now?: () => number;
    readonly stop?: () => Promise<boolean>;
  } | null;
  readonly version: string;
  readonly db: AppDatabase;
  /** Process boundary, injected so tests never spawn ffprobe. */
  readonly probe: Prober;
  /** Absolute folder library roots must live under (`ServerConfig.mediaRoot`). */
  readonly mediaRoot: string;
  /** HTTP boundary to TMDB; null when no key is configured (UC2 disabled). */
  readonly tmdb: TmdbClient | null;
  /** Search relayed by the native engine (ADR-0049); null leaves source search not configured. */
  readonly search?: NativeSearchTransport | null;
  /** Folder the artwork cache writes to and `GET /artwork/:file` serves from. */
  readonly artworkDir: string;
  /** Process boundary to FFmpeg, injected so tests never spawn it (ADR-0006). */
  readonly transcoder: Transcoder;
  /** Parent of the HLS session directories (`ServerConfig.transcodeDir`). */
  readonly transcodeDir: string;
  /** Process boundary to ffprobe for copied resumes (ADR-0023); tests omit it. */
  readonly keyframeProbe?: KeyframeProbe;
  readonly transcodeMaxSessions?: number;
  /** `ServerConfig.publicUrl`: cookie flags, CSRF origin and the setup link (spec auth R6). */
  readonly publicUrl: string;
  /**
   * `ServerConfig.trustProxy`: from these proxy addresses or CIDRs only, `request.ip` comes
   * from `X-Forwarded-For` (spec auth §5).
   */
  readonly trustProxy?: string | null;
  /** Minutes between automatic rescans (`ServerConfig.scanIntervalMin`); 0 or absent disables them. */
  readonly scanIntervalMin?: number;
  /** Minutes between wishlist availability checks (ADR-0030); 0 or absent disables them. */
  readonly wishlistCheckIntervalMin?: number;
  /** Timer boundary of the scan schedule and the wishlist check; injected by tests. */
  readonly scheduleTimer?: {
    readonly setInterval: (run: () => void, ms: number) => unknown;
    readonly clearInterval: (handle: unknown) => void;
  };
  /** Injected so tests hash fast; argon2id with the spec parameters otherwise. */
  readonly hasher?: Hasher;
  /**
   * Receives the raw first-owner setup link while no user exists (UC11). Defaults to a log
   * line: it is the only place the token ever appears.
   */
  readonly onSetupLink?: (link: string) => void;
  /** API requests per client per minute before `429` (spec auth R13); lowered by tests. */
  readonly rateLimitMax?: number;
  /** Fastify's logger (`loggerOptions`); absent or false logs nothing (tests). */
  readonly logger?: LoggerOptions | false;
}

/** Spec auth R13: far above what browsing sends, far below what a script can. */
const RATE_LIMIT_MAX = 300;
/** Media routes get their own bucket, this many times larger (spec auth R13). */
const MEDIA_FACTOR = 10;

function libraryMetadata(options: AppOptions, app: FastifyInstance) {
  const artwork = options.tmdb ? new ArtworkCache(options.artworkDir, options.tmdb) : null;
  const metadata =
    options.tmdb && artwork
      ? new MetadataService({
          repository: new MetadataRepository(options.db),
          client: options.tmdb,
          artwork,
          logger: app.log,
        })
      : null;
  const enrich = metadata ? (library: Library) => metadata.enrich(library) : null;
  return { artwork, metadata, enrich };
}

function movieSourceSearch(options: AppOptions) {
  const sourceRepository = new SourceSearchRepository(options.db);
  return options.search && options.tmdb
    ? new MovieSourceSearch(
        sourceRepository,
        createProwlarrDiscovery({
          transport: options.search,
          archiveMovie: options.retrievalConfig?.archiveMovie,
          metadata: options.tmdb,
          backoff: sourceRepository,
        }),
      )
    : null;
}

/** Builds the HTTP application without listening — the tests inject requests directly. */
export async function buildApp(options: AppOptions): Promise<FastifyInstance> {
  // Trust the listed proxy addresses only, never `true`: a peer outside the list (another
  // container, a local process) cannot forge the client IP, and the right-most address not
  // in the list is the client, so a forged left-most entry is ignored.
  const app = Fastify({
    logger: options.logger ?? false,
    // One `http.request` line per answer instead (spec logging R3, `registerRequestLog`).
    logController: new OneLinePerRequest(),
    trustProxy: options.trustProxy ?? false,
  });

  // An empty JSON body means "no body" (#122, spec library-management R8): `curl -H
  // 'content-type: application/json' -X POST …/scan` must not fail. Anything else keeps
  // Fastify's own parser, prototype-poisoning checks included.
  const parseJson = app.getDefaultJsonParser('error', 'error');
  app.removeContentTypeParser('application/json');
  app.addContentTypeParser('application/json', { parseAs: 'string' }, (request, body, done) => {
    const text = body.toString();
    if (text === '') {
      done(null, undefined);
      return;
    }
    void parseJson(request, text, done);
  });

  // On every reply, errors and streamed media included. The CSP and `frame-ancestors`
  // belong to whatever serves the web build.
  app.addHook('onSend', async (_request, reply, payload) => {
    reply.headers(SECURITY_HEADERS);
    // Answers carry accounts, addresses and progress: no browser or shared-device cache keeps
    // them unless the route chose a policy itself (artwork).
    if (!reply.hasHeader('cache-control')) reply.header('cache-control', 'no-store');
    return payload;
  });

  // Unexpected errors are logged with their cause but never echoed (SQLite messages, paths).
  app.setErrorHandler((error: FastifyError, request, reply) => {
    // A saturated password hasher is a rate limit, not a server fault (spec auth R4).
    if (error instanceof HasherBusyError) {
      return reply.code(429).header('retry-after', '2').send(apiError('too_many_attempts'));
    }
    const status = error.statusCode ?? 500;
    if (status === 429) return reply.code(429).send(apiError('too_many_requests'));
    if (status >= 500) request.log.error(error);
    const body: ApiError = { error: status >= 500 ? 'internal' : 'invalid_request' };
    return reply.code(status).send(body);
  });

  // Global per-client limit (spec auth R13, ADR-0011), a root hook added before the auth
  // hook so it also counts unauthenticated and unmatched requests. Keyed on `request.ip`
  // (trusted proxies only) through `clientKey`, so an IPv6 client counts by its /64. Routes
  // marked `MEDIA_ROUTE` count in a separate, larger bucket: a player bursts there, but a
  // flood of forged cookies is still capped. `LoginLimiter` stays the per-username guard.
  const apiMax = options.rateLimitMax ?? RATE_LIMIT_MAX;
  const isMedia = (request: FastifyRequest): boolean =>
    request.routeOptions.config?.rateBucket === 'media';
  await app.register(rateLimit, {
    global: false,
    // The budget is not advertised on ordinary answers.
    addHeadersOnExceeding: {
      'x-ratelimit-limit': false,
      'x-ratelimit-remaining': false,
      'x-ratelimit-reset': false,
    },
  });
  app.addHook(
    'onRequest',
    app.rateLimit({
      max: (request) => (isMedia(request) ? apiMax * MEDIA_FACTOR : apiMax),
      timeWindow: 60_000,
      keyGenerator: (request) => `${isMedia(request) ? 'media' : 'api'}:${clientKey(request.ip)}`,
      // Thrown to the error handler above, which answers `{ error: 'too_many_requests' }`;
      // the plugin has already set `retry-after`.
      errorResponseBuilder: () => ({ statusCode: 429 }),
    }),
  );

  registerRequestLog(app);

  const cookie = cookiePolicy(options.publicUrl);
  const sessionRepository = new SessionRepository(options.db);
  registerAuthHook(app, { sessions: sessionRepository, cookie });

  // Docker polls it; it reads nothing, so it counts in the larger media bucket. Public, so it
  // tells nothing about the build (#92).
  app.get('/health', { config: { access: 'public', rateBucket: 'media' } }, (): HealthResponse => ({
    status: 'ok',
  }));
  // Signed-in callers only: the account menu shows which build runs (spec app-version).
  app.get('/version', (): VersionResponse => ({ version: options.version }));

  const repository = new LibraryRepository(options.db);
  const lock = new LibraryLock();
  const scanner = new LibraryScanner(repository, options.probe, options.mediaRoot);
  const { artwork, metadata, enrich } = libraryMetadata(options, app);
  registerLibraryRoutes(app, { repository, scanner, lock, mediaRoot: options.mediaRoot, enrich });
  let stopSchedule: (() => Promise<void>) | null = null;
  registerMetadataRoutes(app, {
    repository,
    service: metadata,
    lock,
    artworkDir: options.artworkDir,
  });
  registerPlaybackRoutes(app, { repository, mediaRoot: options.mediaRoot });
  const extractor = new SubtitleExtractor({
    transcoder: options.transcoder,
    dir: join(options.transcodeDir, 'subtitles'),
  });
  registerSubtitleRoutes(app, { repository, extractor, mediaRoot: options.mediaRoot });
  const sessions = new SessionManager({
    transcoder: options.transcoder,
    ...(options.keyframeProbe === undefined ? {} : { keyframeProbe: options.keyframeProbe }),
    dir: options.transcodeDir,
    maxSessions: options.transcodeMaxSessions ?? 1,
    logger: app.log,
  });
  registerSessionRoutes(app, { repository, sessions, mediaRoot: options.mediaRoot });
  const profiles = new ProfileRepository(options.db);
  registerProfileRoutes(app, { profiles });
  const users = new UserRepository(options.db);
  const events = new EventRepository(options.db, app.log);
  const setupToken = new SetupToken();
  const tokens = new TokenRepository(options.db);
  registerAuthRoutes(app, {
    db: options.db,
    users,
    sessions: sessionRepository,
    events,
    hasher: options.hasher ?? new Argon2Hasher(),
    limiter: new LoginLimiter(),
    setupToken,
    tokens,
    profiles,
    cookie,
  });
  registerUserRoutes(app, {
    db: options.db,
    users,
    sessions: sessionRepository,
    tokens,
    events,
    origin: cookie.origin,
  });
  registerProgressRoutes(app, { progress: new ProgressRepository(options.db), profiles });
  const wishlist = new WishlistRepository(options.db);
  const providers = new StaleCache<WatchProviders>(PROVIDERS_TTL_MS, PROVIDERS_MAX, Date.now);
  registerDiscoverRoutes(app, {
    tmdb: options.tmdb,
    artwork,
    artworkDir: options.artworkDir,
    wishlist,
    profiles,
    providers,
  });
  const sourceSearch = movieSourceSearch(options);
  if (options.retrievalConfig && options.retrieval)
    throw new Error('Ambiguous retrieval configuration');
  let retrievalScheduler: RetrievalScheduler | null = null;
  let retrieval = options.retrieval;
  let retrievalOff = options.retrievalOff ?? null;
  let step: RetrievalStartStep | undefined;
  if (options.retrievalConfig) {
    try {
      retrieval = await startMovieRetrieval(
        options.retrievalConfig,
        options,
        sourceSearch,
        app.log,
        (target) => retrievalScheduler?.hasAuthorizedDemand(target) ?? false,
        (next) => {
          step = next;
        },
      );
    } catch {
      // log: n/a — reported just below with a fixed reason and step: the error may name a private path.
      retrievalOff = 'startup_failed';
    }
  }
  // Never retried in this process: only a new start runs every check again (#579).
  if (retrievalOff)
    app.log.error(
      { event: 'retrieval.runtime.unavailable', reason: retrievalOff, step },
      'Film retrieval is off until the next server start; the library is available',
    );
  const unavailable = retrievalOff !== null;
  registerSourceSearchRoutes(app, {
    profiles,
    search: unavailable ? null : sourceSearch,
    unavailable,
  });
  // A guarded create can take 30 seconds. Only the scheduler stop cycle retains its 10-second budget.
  const cycleBudgetMs = options.retrievalConfig ? 45_000 : undefined;
  retrievalScheduler = retrieval
    ? new RetrievalScheduler(
        retrieval.engine,
        retrieval.authorize,
        app.log,
        retrieval.settings,
        retrieval.now,
        undefined,
        cycleBudgetMs,
      )
    : null;
  registerRetrievalSchedulerRoutes(app, {
    profiles,
    scheduler: retrievalScheduler,
    unavailable,
    targets: new MovieRetrievalTargetRepository(options.db),
  });
  const retrievedPlayback =
    retrieval?.playback && retrievalScheduler
      ? new RetrievedMoviePlayback(
          retrieval.playback,
          new RetrievedMovieRepository(options.db),
          sessions,
          retrievalScheduler,
          (principal) =>
            profiles.exists(principal.accountId, principal.profileId)
              ? retrieval.authorize(principal)
              : undefined,
          app.log,
          retrieval.now,
        )
      : null;
  registerRetrievedMovieRoutes(app, { profiles, playback: retrievedPlayback, unavailable });
  let stopRetrieval: (() => Promise<boolean>) | undefined;
  const notifications = new NotificationRepository(options.db);
  const myProviders = new MyProviderRepository(options.db);
  registerNotificationRoutes(app, { notifications, myProviders, profiles });
  registerTitleLinkRoutes(app, { links: new TitleLinkRepository(options.db) });
  let stopCheck: (() => Promise<void>) | null = null;
  // Sessions live in memory: directories left by a previous run belong to no one.
  app.addHook('onReady', async () => {
    await sessions.clean();
    if (retrievalScheduler)
      stopRetrieval = startRetrievalScheduler(retrievalScheduler, app.log, options.scheduleTimer);
    if ((options.scanIntervalMin ?? 0) > 0) {
      stopSchedule = startScanSchedule({
        intervalMin: options.scanIntervalMin ?? 0,
        libraries: () => repository.listLibraries(),
        scan: (library) => scanLibrary({ lock, scanner, enrich }, library, app.log),
        logger: app.log,
        ...options.scheduleTimer,
      });
    }
    if ((options.wishlistCheckIntervalMin ?? 0) > 0) {
      const tmdb = options.tmdb;
      stopCheck = startAvailabilityCheck({
        intervalMin: options.wishlistCheckIntervalMin ?? 0,
        wishlist,
        notifications,
        myProviders,
        offers: tmdb ? freshWatchProvidersOf(providers, tmdb) : null,
        logger: app.log,
        ...options.scheduleTimer,
      });
    }
    const now = new Date();
    notifications.purge(now);
    sessionRepository.purge(now);
    events.purge(now);
    tokens.purge(now);
    if (users.isEmpty()) {
      const link = `${cookie.origin}/#/setup/${setupToken.issue()}`;
      (
        options.onSetupLink ??
        ((l) =>
          app.log.warn(
            { event: 'auth.setup_link', setupLink: l },
            'no account yet: open the setup link (valid 1 h)',
          ))
      )(link);
    }
  });
  // preClose runs before the server waits for open responses (a film stream can last hours).
  app.addHook('preClose', async () => {
    // Kill FFmpeg first: a scan in flight may outlast the shutdown deadline.
    extractor.closeAll();
    const [retrievalStopped] = await Promise.all([
      stopRetrieval?.(),
      retrievedPlayback?.stop(),
      sessions.closeAll(),
      stopSchedule?.(),
      stopCheck?.(),
      sourceSearch?.stop(),
    ]);
    const runtimeStopped = await retrieval?.stop?.();
    if (runtimeStopped === false)
      app.log.warn(
        { event: 'retrieval.runtime.shutdown_unconfirmed' },
        'Movie runtime shutdown remains unconfirmed',
      );
    if (retrievalStopped === false)
      app.log.warn(
        { event: 'retrieval.scheduler.shutdown_unconfirmed' },
        'Retrieval shutdown remains unconfirmed',
      );
  });

  return app;
}
