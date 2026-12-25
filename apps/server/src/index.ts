import { mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { buildApp } from './app.js';
import { loadConfig, trustProxyWarning } from './config.js';
import { openDatabase } from './db/index.js';
import { createFfprobe } from './library/ffprobe.js';
import { loggerOptions } from './logging.js';
import { createTmdbClient } from './metadata/tmdb-client.js';
import { createKeyframeProbe } from './playback/keyframe-probe.js';
import { createTranscoder } from './playback/transcoder.js';
import { createNativeSearchTransport } from './retrieval/native-search-transport.js';
import { loadRetrievalConfig } from './retrieval/server-config.js';
import { installShutdownHandlers } from './shutdown.js';

const config = loadConfig(process.env);
await mkdir(dirname(config.databasePath), { recursive: true });
// `@fastify/static` checks its root at start-up; the cache would only create it on first write.
await mkdir(config.artworkDir, { recursive: true });

const loadedRetrieval = await loadRetrievalConfig(process.env['RETRIEVAL_ENABLED']);
const retrievalConfig = typeof loadedRetrieval === 'string' ? null : loadedRetrieval;
const app = await buildApp({
  retrievalConfig: retrievalConfig
    ? { ...retrievalConfig, ffmpegPath: config.ffmpegPath, ffprobePath: config.ffprobePath }
    : null,
  retrievalOff: typeof loadedRetrieval === 'string' ? loadedRetrieval : null,
  version: config.appVersion,
  db: openDatabase(config.databasePath),
  probe: createFfprobe(config.ffprobePath),
  mediaRoot: config.mediaRoot,
  tmdb: config.tmdbApiKey
    ? createTmdbClient({
        apiKey: config.tmdbApiKey,
        language: config.tmdbLanguage,
        fetch: globalThis.fetch,
      })
    : null,
  // The relay shares the private directory, not the key; the engine holds the Prowlarr key.
  search: retrievalConfig
    ? createNativeSearchTransport({
        socketPath: join(dirname(retrievalConfig.socketPath), 'search.sock'),
        credential: {
          ...retrievalConfig.searchCredential,
          key: Buffer.from(retrievalConfig.searchCredential.key, 'hex'),
        },
      })
    : null,
  artworkDir: config.artworkDir,
  transcoder: createTranscoder(config.ffmpegPath),
  keyframeProbe: createKeyframeProbe(config.ffmpegPath),
  transcodeDir: config.transcodeDir,
  transcodeMaxSessions: config.transcodeMaxSessions,
  publicUrl: config.publicUrl,
  trustProxy: config.trustProxy,
  scanIntervalMin: config.scanIntervalMin,
  wishlistCheckIntervalMin: config.wishlistCheckIntervalMin,
  logger: loggerOptions(config.logLevel),
});

const proxyWarning = trustProxyWarning(config);
if (proxyWarning) app.log.warn(proxyWarning);
if (!config.tmdbApiKey) app.log.warn('TMDB_API_KEY not set: metadata enrichment disabled');
app.log.info(
  {
    event: 'server.config',
    logLevel: config.logLevel,
    scanIntervalMin: config.scanIntervalMin,
    wishlistCheckIntervalMin: config.wishlistCheckIntervalMin,
  },
  'configuration loaded',
);

installShutdownHandlers(app, process);

try {
  await app.listen({ port: config.port, host: config.host });
} catch (error) {
  app.log.error(error);
  await app.close();
  process.exit(1);
}
