import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { FastifyBaseLogger } from 'fastify';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AppOptions } from '../app.js';
import { openDatabase, type AppDatabase } from '../db/index.js';
import { libraries, media, profiles, users } from '../db/schema.js';
import type { MovieSourceSearch } from '../discover/source-search.js';
import type { ProbeResult } from '../library/ffprobe.js';
import { startMovieRetrieval, type ServerRetrieval } from './server-runtime.js';

// Boundaries only: the cache filesystem, the native control socket and the heavy runtime
// composition (covered by movie-runtime.integration.test.ts). Repositories stay real.
const boundary = vi.hoisted(() => ({
  releaseClosedSessions: vi.fn(),
  openCacheFiles: vi.fn(),
  createNativeMovieTransports: vi.fn(),
  createMovieRuntime: vi.fn(),
  createProwlarrMetainfoReader: vi.fn(),
}));
vi.mock('./closed-session.js', () => ({
  releaseClosedSessions: boundary.releaseClosedSessions,
}));
vi.mock('./cache-files.js', () => ({ openCacheFiles: boundary.openCacheFiles }));
vi.mock('./native-control-transport.js', () => ({
  createNativeMovieTransports: boundary.createNativeMovieTransports,
}));
vi.mock('./movie-runtime.js', () => ({ createMovieRuntime: boundary.createMovieRuntime }));
vi.mock('./prowlarr-metainfo-reader.js', () => ({
  createProwlarrMetainfoReader: boundary.createProwlarrMetainfoReader,
}));

const pin = {
  tmdbId: 603,
  imdbId: 'tt0133093',
  indexerId: 7,
  identifier: 'the-matrix.1999',
  searchTitle: 'The Matrix',
  infoHash: 'e'.repeat(40),
  payloadBytes: 1024,
  filename: 'The Matrix 1999.mp4',
};

const baseConfig: ServerRetrieval = {
  kind: 'popcorntv-server-retrieval-v1',
  socketPath: '/run/popcorntv-retrieval/control.sock',
  credential: { name: 'retrieval-control', key: 'ab'.repeat(32), expiresAtMs: 1 },
  searchCredential: { name: 'retrieval-search', key: 'cd'.repeat(32), expiresAtMs: 1 },
  client: {
    installationId: 'c'.repeat(16),
    clientId: 'd'.repeat(64),
    storageId: '6f1c2a4e-1b2d-4c3e-8f4a-5b6c7d8e9f01',
    namespaceId: 'net:[4026531840]',
  },
  cacheRoot: '/srv/retrieval/cache',
  writerRoots: ['/srv/retrieval/cache'],
  ownerLimitBytes: 1024 ** 3,
  provisioningAllowanceBytes: 65536,
  allocation: {
    device: '2049',
    inode: '12',
    blockBytes: 4096,
    hardBytes: 1024 ** 3,
    maximumPayloadBytes: 1024 ** 2,
    generationOverheadBytes: 131072,
  },
  adultProfiles: [
    { accountId: 'owner', profileId: 'adult', group: 'household' },
    { accountId: 'owner', profileId: 'ghost', group: 'guest' },
  ],
  trackers: ['https://tracker.example/announce'],
  linkBytesPerSecond: 1000,
  ffmpegPath: '/usr/bin/ffmpeg',
  ffprobePath: '/usr/bin/ffprobe',
};

type Local = (tmdbId: number, signal: AbortSignal) => Promise<string>;
type Admit = (selection: {
  tmdbId: number;
  indexerId: number;
  reference: string;
  expectedBytes: number;
}) => boolean;

describe('startMovieRetrieval', () => {
  let db: AppDatabase;
  let root: string;
  let logger: FastifyBaseLogger;
  let files: { close: ReturnType<typeof vi.fn> };
  let runtime: {
    engine: { inspect: ReturnType<typeof vi.fn> };
    playback: object;
    stop: ReturnType<typeof vi.fn>;
  };
  let probe: ReturnType<typeof vi.fn<(path: string) => Promise<ProbeResult>>>;
  let searchCall: ReturnType<typeof vi.fn<(tmdbId: number) => Promise<unknown>>>;
  let source: MovieSourceSearch;

  const options = (patch: Partial<AppOptions> = {}): AppOptions =>
    ({
      db,
      tmdb: {},
      search: {},
      mediaRoot: root,
      probe,
      ...patch,
    }) as unknown as AppOptions;
  const start = (config: ServerRetrieval = baseConfig, patch: Partial<AppOptions> = {}) =>
    startMovieRetrieval(config, options(patch), source, logger, () => true);
  const started = async (config: ServerRetrieval = baseConfig) => {
    const result = await start(config);
    const { settings, stop } = result;
    if (!settings || !stop) throw new Error('settings and stop are part of the contract');
    return { ...result, settings, stop };
  };
  const localStatus = (): Local =>
    (boundary.createMovieRuntime.mock.calls[0]?.[0] as { localStatus: Local }).localStatus;
  const admit = (): Admit =>
    (boundary.createProwlarrMetainfoReader.mock.calls[0]?.[0] as { admit: Admit }).admit;
  const addMedia = (id: string, tmdbId: number, filePath: string | null, rootPath: string) => {
    db.insert(libraries)
      .values({ id: 'lib-' + id, name: id, rootPath, kind: 'films', createdAt: 'now' })
      .run();
    db.insert(media)
      .values({
        id,
        libraryId: 'lib-' + id,
        kind: 'film',
        title: id,
        filePath,
        tmdbId,
      })
      .run();
  };

  beforeEach(async () => {
    db = openDatabase(':memory:');
    root = await mkdtemp(join(tmpdir(), 'pctv-runtime-'));
    logger = { info: vi.fn(), warn: vi.fn() } as unknown as FastifyBaseLogger;
    files = { close: vi.fn() };
    runtime = {
      engine: { inspect: vi.fn().mockResolvedValue(undefined) },
      playback: { marker: true },
      stop: vi.fn().mockResolvedValue(true),
    };
    probe = vi.fn().mockResolvedValue({ durationSec: 1, streams: [] });
    searchCall = vi.fn().mockResolvedValue('ok');
    source = { search: searchCall } as unknown as MovieSourceSearch;
    boundary.openCacheFiles.mockReturnValue(files);
    boundary.createNativeMovieTransports.mockReturnValue({ control: 'native' });
    boundary.createMovieRuntime.mockResolvedValue(runtime);
    boundary.createProwlarrMetainfoReader.mockReturnValue('metainfo');
    db.insert(users)
      .values({
        id: 'owner',
        username: 'owner',
        usernameKey: 'owner',
        passwordHash: 'x',
        role: 'owner',
        createdAt: 'now',
      })
      .run();
    db.insert(profiles)
      .values({
        id: 'adult',
        userId: 'owner',
        name: 'Adult',
        nameKey: 'adult',
        avatar: 'red',
        createdAt: 'now',
      })
      .run();
  });

  afterEach(async () => {
    vi.restoreAllMocks();
    Object.values(boundary).forEach((mock) => mock.mockReset());
    await rm(root, { recursive: true, force: true });
  });

  describe('startup preconditions', () => {
    it.each([
      ['no metadata client', { tmdb: null }, source],
      ['no native search transport', { search: null }, source],
      ['no discovery search', {}, null],
    ])('refuses to start with %s before touching any file', async (_case, patch, search) => {
      await expect(
        startMovieRetrieval(baseConfig, options(patch), search, logger, () => true),
      ).rejects.toThrow('Movie retrieval requires metadata and discovery');
      expect(boundary.openCacheFiles).not.toHaveBeenCalled();
      expect(boundary.createNativeMovieTransports).not.toHaveBeenCalled();
    });

    it('lets an open-cache failure surface unmasked, with nothing to stop', async () => {
      boundary.openCacheFiles.mockImplementation(() => {
        throw new Error('Cache root unavailable');
      });
      await expect(start()).rejects.toThrow('Cache root unavailable');
      expect(boundary.createMovieRuntime).not.toHaveBeenCalled();
    });
  });

  describe('wiring', () => {
    it('hands the configured edges to the native transports with a binary key', async () => {
      await start();
      const call = boundary.createNativeMovieTransports.mock.calls[0]?.[0] as {
        socketPath: string;
        client: unknown;
        credential: { name: string; key: Buffer; expiresAtMs: number };
      };
      expect(call.socketPath).toBe(baseConfig.socketPath);
      expect(call.client).toBe(baseConfig.client);
      expect(call.credential.name).toBe('retrieval-control');
      expect(call.credential.key).toEqual(Buffer.from('ab'.repeat(32), 'hex'));
      expect(call.credential.key).toHaveLength(32);
    });

    it('rejects a separate cache root before opening either directory', async () => {
      await expect(
        start({ ...baseConfig, writerRoots: ['/srv/retrieval/transfer/downloads'] }),
      ).rejects.toThrow('Film storage must match');
      expect(boundary.openCacheFiles).not.toHaveBeenCalled();
    });

    it('forgets the films of closed sessions before the film records are read', async () => {
      const closedContainers = ['e'.repeat(64)];
      await start({ ...baseConfig, closedContainers });
      expect(boundary.releaseClosedSessions).toHaveBeenCalledWith(
        db,
        baseConfig.client,
        closedContainers,
        logger,
      );
      const order = (mock: ReturnType<typeof vi.fn>) => mock.mock.invocationCallOrder[0];
      expect(order(boundary.releaseClosedSessions)).toBeLessThan(
        order(boundary.createMovieRuntime) ?? 0,
      );
    });

    it('opens only the guarded film root in read-only mode', async () => {
      await start();
      expect(boundary.openCacheFiles).toHaveBeenCalledWith(
        baseConfig.cacheRoot,
        root,
        baseConfig.provisioningAllowanceBytes,
        undefined,
        { readonlyPayloads: true },
      );
    });

    it('serialises transfers and derives the payload ceiling from the link rate', async () => {
      const result = await started({ ...baseConfig, linkBytesPerSecond: 1001 });
      const given = boundary.createMovieRuntime.mock.calls[0]?.[0] as {
        payloadRateCeilingBytesPerSecond: number;
        ownerLimitBytes: number;
        ffmpegPath: string;
        ffprobePath: string;
        client: unknown;
        allocation: { storageId: string; hardBytes: number };
        files: unknown;
        metadata: unknown;
        trackers: () => readonly string[];
        archiveMovie: unknown;
        control: string;
      };
      expect(result.settings.maxConcurrent).toBe(1);
      expect(result.settings.linkBytesPerSecond).toBe(1001);
      expect(given.payloadRateCeilingBytesPerSecond).toBe(
        Math.floor((1001 * result.settings.bandwidthPercent) / 100),
      );
      expect(Number.isInteger(given.payloadRateCeilingBytesPerSecond)).toBe(true);
      expect(given.ownerLimitBytes).toBe(baseConfig.ownerLimitBytes);
      expect(given.ffmpegPath).toBe('/usr/bin/ffmpeg');
      expect(given.ffprobePath).toBe('/usr/bin/ffprobe');
      expect(given.client).toBe(baseConfig.client);
      expect(given.allocation.storageId).toBe(baseConfig.client.storageId);
      expect(given.allocation.hardBytes).toBe(baseConfig.allocation.hardBytes);
      expect(given.files).toBe(files);
      expect(given.control).toBe('native');
      expect(given.trackers()).toEqual(baseConfig.trackers);
      expect(given.archiveMovie).toBeUndefined();
    });

    it('passes the archive pin to the runtime', async () => {
      await start({ ...baseConfig, archiveMovie: pin });
      const given = boundary.createMovieRuntime.mock.calls[0]?.[0] as { archiveMovie: unknown };
      expect(given.archiveMovie).toBe(pin);
    });

    it('forwards the demand authorisation callback', async () => {
      const authorizedDemand = vi.fn().mockReturnValue(false);
      await startMovieRetrieval(baseConfig, options(), source, logger, authorizedDemand);
      const given = boundary.createMovieRuntime.mock.calls[0]?.[0] as {
        authorizedDemand: (id: string) => boolean;
      };
      expect(given.authorizedDemand('t1')).toBe(false);
      expect(authorizedDemand).toHaveBeenCalledWith('t1');
    });

    it('returns the engine and playback of the runtime after a bounded inspection', async () => {
      const result = await start();
      expect(result.engine).toBe(runtime.engine);
      expect(result.playback).toBe(runtime.playback);
      expect(runtime.engine.inspect).toHaveBeenCalledTimes(1);
      const signal = runtime.engine.inspect.mock.calls[0]?.[0] as AbortSignal;
      expect(signal).toBeInstanceOf(AbortSignal);
      expect(signal.aborted).toBe(false);
    });
  });

  describe('archive pin admission of cached discovery', () => {
    const selection = { tmdbId: 603, indexerId: 7, reference: pin.infoHash, expectedBytes: 1024 };

    it('admits every selection when no pin is configured', async () => {
      await start();
      expect(admit()({ ...selection, indexerId: 999, expectedBytes: 1 })).toBe(true);
    });

    it('admits the pinned selection exactly', async () => {
      await start({ ...baseConfig, archiveMovie: pin });
      expect(admit()(selection)).toBe(true);
    });

    it('admits other titles even with a pin', async () => {
      await start({ ...baseConfig, archiveMovie: pin });
      expect(admit()({ ...selection, tmdbId: 1, indexerId: 1, reference: 'x' })).toBe(true);
    });

    it.each([
      ['another indexer', { indexerId: 8 }],
      ['another reference', { reference: 'f'.repeat(40) }],
      ['another size', { expectedBytes: 1025 }],
    ])('refuses the pinned title from %s', async (_case, patch) => {
      await start({ ...baseConfig, archiveMovie: pin });
      expect(admit()({ ...selection, ...patch })).toBe(false);
    });

    it('reads discovery through the native search and the source repository', async () => {
      await start();
      const given = boundary.createProwlarrMetainfoReader.mock.calls[0]?.[0] as {
        transport: unknown;
        repository: unknown;
      };
      expect(given.transport).toBeDefined();
      expect(given.repository).toBeDefined();
      expect(boundary.createMovieRuntime.mock.calls[0]?.[0]).toMatchObject({
        metainfo: 'metainfo',
      });
    });
  });

  describe('authorize', () => {
    it('grants an adult profile that is configured and exists', async () => {
      const result = await start();
      expect(result.authorize({ accountId: 'owner', profileId: 'adult' })).toEqual({
        adult: true,
        group: 'household',
      });
    });

    it('refuses a configured profile that no longer exists', async () => {
      const result = await start();
      expect(result.authorize({ accountId: 'owner', profileId: 'ghost' })).toBeUndefined();
    });

    it.each([
      ['an unknown profile', { accountId: 'owner', profileId: 'other' }],
      ['an unknown account', { accountId: 'stranger', profileId: 'adult' }],
    ])('refuses %s', async (_case, caller) => {
      const result = await start();
      expect(result.authorize(caller)).toBeUndefined();
    });
  });

  describe('localStatus', () => {
    const signal = () => new AbortController().signal;
    let file: string;

    beforeEach(async () => {
      file = join(root, 'library', 'matrix.mp4');
      await mkdir(join(root, 'library'));
      await writeFile(file, 'x');
    });

    it('asks discovery and answers needs_preparation for a title with no local match', async () => {
      await start();
      await expect(localStatus()(603, signal())).resolves.toBe('needs_preparation');
      expect(searchCall).toHaveBeenCalledWith(603);
      expect(probe).not.toHaveBeenCalled();
    });

    it('answers unresolved when the search itself created a local match', async () => {
      await start();
      searchCall.mockImplementation(async () => {
        addMedia('late', 5, null, join(root, 'library'));
      });
      await expect(localStatus()(5, signal())).resolves.toBe('unresolved');
    });

    it('answers already_playable when the local file has a video stream', async () => {
      addMedia('m1', 603, file, join(root, 'library'));
      probe.mockResolvedValue({
        durationSec: 5,
        streams: [
          { type: 'audio', codec: 'aac', width: null, height: null, language: null },
          { type: 'video', codec: 'h264', width: 1, height: 1, language: null },
        ],
      });
      await start();
      await expect(localStatus()(603, signal())).resolves.toBe('already_playable');
      expect(probe).toHaveBeenCalledWith(file);
      expect(searchCall).not.toHaveBeenCalled();
    });

    it('answers unresolved when the local file has no video stream', async () => {
      addMedia('m1', 603, file, join(root, 'library'));
      probe.mockResolvedValue({
        durationSec: 5,
        streams: [{ type: 'audio', codec: 'aac', width: null, height: null, language: null }],
      });
      await start();
      await expect(localStatus()(603, signal())).resolves.toBe('unresolved');
    });

    it('answers unresolved when the matched row has no file', async () => {
      addMedia('m1', 603, null, join(root, 'library'));
      await start();
      await expect(localStatus()(603, signal())).resolves.toBe('unresolved');
      expect(probe).not.toHaveBeenCalled();
    });

    it('answers unresolved when the file escapes the media root', async () => {
      const outside = await mkdtemp(join(tmpdir(), 'pctv-outside-'));
      try {
        await writeFile(join(outside, 'x.mp4'), 'x');
        addMedia('m1', 603, join(outside, 'x.mp4'), outside);
        await start();
        await expect(localStatus()(603, signal())).resolves.toBe('unresolved');
        expect(probe).not.toHaveBeenCalled();
      } finally {
        await rm(outside, { recursive: true, force: true });
      }
    });

    it('answers unresolved when the file vanished from disk', async () => {
      addMedia('m1', 603, join(root, 'library', 'gone.mp4'), join(root, 'library'));
      await start();
      await expect(localStatus()(603, signal())).resolves.toBe('unresolved');
    });

    it('propagates a probe failure', async () => {
      addMedia('m1', 603, file, join(root, 'library'));
      probe.mockRejectedValue(new Error('ffprobe failed'));
      await start();
      await expect(localStatus()(603, signal())).rejects.toThrow('ffprobe failed');
    });

    it('stops at once when already aborted', async () => {
      await start();
      const controller = new AbortController();
      controller.abort(new Error('cancelled'));
      await expect(localStatus()(603, controller.signal)).rejects.toThrow('cancelled');
      expect(searchCall).not.toHaveBeenCalled();
    });

    it('stops when aborted during the probe', async () => {
      addMedia('m1', 603, file, join(root, 'library'));
      const controller = new AbortController();
      probe.mockImplementation(async () => {
        controller.abort(new Error('cancelled'));
        return { durationSec: 1, streams: [] };
      });
      await start();
      await expect(localStatus()(603, controller.signal)).rejects.toThrow('cancelled');
    });

    it('stops when aborted during the search', async () => {
      const controller = new AbortController();
      searchCall.mockImplementation(async () => {
        controller.abort(new Error('cancelled'));
      });
      await start();
      await expect(localStatus()(603, controller.signal)).rejects.toThrow('cancelled');
    });

    it('propagates a search failure', async () => {
      searchCall.mockRejectedValue(new Error('prowlarr down'));
      await start();
      await expect(localStatus()(603, signal())).rejects.toThrow('prowlarr down');
    });
  });

  describe('stop', () => {
    it('closes the cache files once the runtime drained', async () => {
      const result = await started();
      await expect(result.stop()).resolves.toBe(true);
      expect(runtime.stop).toHaveBeenCalledTimes(1);
      expect(files.close).toHaveBeenCalledTimes(1);
    });

    it('keeps the cache files open while work has not drained', async () => {
      runtime.stop.mockResolvedValue(false);
      const result = await started();
      await expect(result.stop()).resolves.toBe(false);
      expect(files.close).not.toHaveBeenCalled();
    });

    it('propagates a runtime stop failure without closing the files', async () => {
      runtime.stop.mockRejectedValue(new Error('stuck'));
      const result = await started();
      await expect(result.stop()).rejects.toThrow('stuck');
      expect(files.close).not.toHaveBeenCalled();
    });
  });

  describe('failed startup', () => {
    const fail = () => {
      throw new Error('Refused');
    };
    it.each([
      ['metadata', { tmdb: null }, () => {}],
      ['credential', {}, () => boundary.createNativeMovieTransports.mockImplementation(fail)],
      ['storage', {}, () => boundary.openCacheFiles.mockImplementation(fail)],
      ['engine', {}, () => runtime.engine.inspect.mockRejectedValue(new Error('Refused'))],
    ] as const)('names %s as the last step before the refusal', async (step, patch, arrange) => {
      arrange();
      const onStep = vi.fn();
      await expect(
        startMovieRetrieval(baseConfig, options(patch), source, logger, () => true, onStep),
      ).rejects.toThrow();
      expect(onStep).toHaveBeenLastCalledWith(step);
    });

    it('masks a runtime creation failure and releases the cache files', async () => {
      boundary.createMovieRuntime.mockRejectedValue(new Error('Movie cache recovery unconfirmed'));
      await expect(start()).rejects.toThrow(/^Movie retrieval startup unconfirmed$/);
      expect(files.close).toHaveBeenCalledTimes(1);
      expect(runtime.stop).not.toHaveBeenCalled();
    });

    it('stops the runtime and releases the files when the first inspection fails', async () => {
      runtime.engine.inspect.mockRejectedValue(new Error('qBittorrent unreachable'));
      await expect(start()).rejects.toThrow(/^Movie retrieval startup unconfirmed$/);
      expect(runtime.stop).toHaveBeenCalledTimes(1);
      expect(files.close).toHaveBeenCalledTimes(1);
    });

    it('keeps the files open when the failed runtime did not drain', async () => {
      runtime.engine.inspect.mockRejectedValue(new Error('timeout'));
      runtime.stop.mockResolvedValue(false);
      await expect(start()).rejects.toThrow(/^Movie retrieval startup unconfirmed$/);
      expect(files.close).not.toHaveBeenCalled();
      expect(logger.warn).toHaveBeenCalledWith(
        { event: 'retrieval.runtime.shutdown_unconfirmed' },
        expect.any(String),
      );
    });

    it('does not leak the underlying error text', async () => {
      runtime.engine.inspect.mockRejectedValue(new Error('secret-socket-path'));
      await expect(start()).rejects.not.toThrow(/secret-socket-path/);
    });
  });
});
