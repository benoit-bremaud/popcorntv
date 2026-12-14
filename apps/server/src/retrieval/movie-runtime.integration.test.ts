import { execFileSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { appendFileSync, readFileSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { buildApp } from '../app.js';
import { openDatabase } from '../db/index.js';
import { SourceSearchRepository } from '../discover/source-search-repository.js';
import { ProfileRepository } from '../profiles/repository.js';
import { createAccount, testAuthOptions, TEST_PUBLIC_URL } from '../test-fixtures.js';
import { createTranscoder } from '../playback/transcoder.js';
import { openCacheFiles } from './cache-files.js';
import { createProwlarrMetainfoReader } from './prowlarr-metainfo-reader.js';
import { createMovieRuntime } from './movie-runtime.js';
import type { QbittorrentSnapshot } from './qbittorrent-control.js';
import type { RegistrationPlan } from './registration-repository.js';
import { DEFAULT_SCHEDULER_SETTINGS } from './scheduler.js';

const tracker = 'https://tracker.example/announce';

describe.runIf(process.env['FFMPEG_IT'] === '1')('retrieved MP4 journey', () => {
  const peer =
    process.env['PCTV_ARCHIVE_SHEET_IT'] === '1' ? process.env['PCTV_PEER_FIXTURE'] : undefined;
  it.each(peer ? ['sheet'] : ['complete', 'partial', 'late'])(
    'serves authenticated HLS with %s delivery',
    async (mode) => {
      const root = await mkdtemp(join(tmpdir(), 'pctv-first-movie-'));
      const db = openDatabase(':memory:');
      const cacheRoot = join(root, 'cache');
      await mkdir(cacheRoot, { mode: 0o700 });
      const files = openCacheFiles(cacheRoot, null, 65_536);
      let movie: Awaited<ReturnType<typeof createMovieRuntime>> | undefined;
      let app: Awaited<ReturnType<typeof buildApp>> | undefined;
      let mirror: ReturnType<typeof setInterval> | undefined;
      try {
        const path = peer ? join(peer, 'front.mp4') : join(root, 'movie.mp4');
        if (!peer) {
          const subtitle = join(root, 'fr.srt');
          await writeFile(
            subtitle,
            '1\n00:00:00,000 --> 00:00:02,000\nBonjour, le film fonctionne.\n' +
              (mode === 'late' ? '\n2\n00:00:20,000 --> 00:00:22,000\nFin du film.\n' : ''),
          );

          execFileSync(
            'ffmpeg',
            [
              '-v',
              'error',
              '-filter_threads',
              '1',
              '-f',
              'lavfi',
              '-i',
              mode === 'complete'
                ? 'color=size=1280x720:rate=24:duration=3'
                : 'testsrc2=size=1280x720:rate=12:duration=24',
              '-f',
              'lavfi',
              '-i',
              mode === 'complete' ? 'sine=duration=3' : 'sine=duration=24',
              '-i',
              subtitle,
              '-map',
              '0:v',
              '-map',
              '1:a',
              '-map',
              '2:s',
              '-c:v',
              'libx264',
              '-preset',
              'ultrafast',
              '-g',
              '12',
              '-threads:v',
              '1',
              '-pix_fmt',
              'yuv420p',
              '-c:a',
              'aac',
              '-c:s',
              'mov_text',
              '-metadata:s:a:0',
              'language=fra',
              '-metadata:s:s:0',
              'language=fra',
              '-movflags',
              '+faststart',
              path,
            ],
            { timeout: 30_000 },
          );
        }
        const bytes = await readFile(path);
        const received = peer ? join(peer, 'received', 'Archive (2026).mp4') : undefined;
        const pieceSize = 16_384;
        const hashes: Buffer[] = [];
        for (let at = 0; at < bytes.length; at += pieceSize)
          hashes.push(
            createHash('sha1')
              .update(bytes.subarray(at, at + pieceSize))
              .digest(),
          );
        const info = Buffer.concat([
          Buffer.from(
            `d6:lengthi${bytes.length}e4:name9:movie.mp412:piece lengthi${pieceSize}e6:pieces${hashes.length * 20}:`,
          ),
          ...hashes,
          Buffer.from('e'),
        ]);
        const metainfo = Buffer.concat([
          Buffer.from(`d8:announce${tracker.length}:${tracker}4:info`),
          info,
          Buffer.from('e'),
        ]);
        const reference = createHash('sha1').update(info).digest('hex');
        const now = 1_000_000;
        const owner = createAccount(db);
        const profiles = new ProfileRepository(db);
        const profile = profiles.list(owner.userId)[0];
        if (!profile) throw new Error('Expected owner profile');
        const client = {
          installationId: 'a'.repeat(16),
          clientId: 'b'.repeat(64),
          namespaceId: 'net:[1234]',
          storageId: randomUUID(),
        };
        let plan: RegistrationPlan | undefined;
        let generation: string | undefined;
        let delivered = received
          ? 0
          : mode === 'complete'
            ? bytes.length
            : Math.floor(hashes.length * 0.6) * pieceSize;
        let downloaded = false;
        let running = false;
        let limit = 1;
        const events: string[] = [];
        const snapshot = (): QbittorrentSnapshot => {
          if (!plan) throw new Error('Missing native fixture registration');
          const directory = generation ?? plan.attemptId;
          return {
            authority: { ...client, observedAtMs: now, vpnReady: true, ratePolicyEnforced: true },
            info: [
              {
                hash: reference,
                infohash_v1: reference,
                infohash_v2: '',
                has_metadata: true,
                content_path: `/data/${directory}/payload`,
                save_path: `/data/${directory}`,
                tags: `pctv-attempt-${plan.attemptId}`,
                auto_tmm: false,
                force_start: false,
                seq_dl: true,
                state: running ? 'downloading' : 'stoppedDL',
                total_size: bytes.length,
                dl_limit: limit,
                downloaded: downloaded ? delivered : 0,
                completed: downloaded ? delivered : 0,
                progress: downloaded ? delivered / bytes.length : 0,
              },
            ],
            properties: {
              save_path: `/data/${directory}`,
              total_size: bytes.length,
              piece_size: pieceSize,
              dl_limit: limit,
              total_downloaded: downloaded ? delivered : 0,
            },
            files: [{ index: 0, name: 'payload', size: bytes.length }],
            pieceHashes: hashes.map((hash) => hash.toString('hex')),
            pieceStates: hashes.map((_, i) => (downloaded && i * pieceSize < delivered ? 2 : 0)),
          };
        };
        movie = await createMovieRuntime({
          db,
          files,
          client,
          payloadRateCeilingBytesPerSecond: 700_000,
          ownerLimitBytes: 1024 ** 3,
          ffprobePath: 'ffprobe',
          ffmpegPath: 'ffmpeg',
          logger: { info: () => undefined, warn: () => undefined },
          now: () => now,
          metadata: {
            details: async () => ({
              id: 603,
              kind: 'movie',
              title: 'Fixture movie',
              originalLanguage: 'fr',
              overview: '',
              genres: [],
              date: '',
              runtimeMin: 1,
              poster_path: null,
              backdrop_path: null,
              vote_average: 0,
              vote_count: 0,
              cast: [],
            }),
          },
          authorizedDemand: () => true,
          trackers: () => [tracker],
          localStatus: async () => 'needs_preparation',
          metainfo: createProwlarrMetainfoReader({
            origin: 'http://127.0.0.1:19696',
            apiKey: 'b'.repeat(32),
            apiKeyExpiresAtMs: now + 60_000,
            metadataRateBytesPerSecond: 100_000,
            now: () => now,
            repository: new SourceSearchRepository(db, () => now),
            // External native qualification is synthetic; source storage, HTTP bounds and admission are real.
            observe: async (selected) => ({
              origin: 'http://127.0.0.1:19696',
              sourceId: selected.sourceId,
              metainfoPath: selected.metainfoPath,
              containerId: 'c'.repeat(64),
              imageId: 'sha256:' + 'd'.repeat(64),
              networkNamespace: 'net:[1234]',
              policyFingerprint: 'e'.repeat(64),
              maximumMetainfoBytes: 2 * 1024 * 1024,
              maximumBytesPerSecond: 100_000,
              observedAtMs: now,
            }),
            fetch: async (input, init) => {
              expect(String(input)).toBe(
                'http://127.0.0.1:19696/1/download?link=private-token&file=movie',
              );
              expect(init?.redirect).toBe('error');
              events.push('metainfo');
              return new Response(metainfo, {
                headers: { 'content-type': 'application/x-bittorrent' },
              });
            },
          }),
          register: {
            async registerStopped(value, received, canDispatch) {
              expect(canDispatch()).toBe(true);
              expect(Buffer.from(received)).toEqual(
                Buffer.concat([
                  Buffer.from(
                    `d8:announce${tracker.length}:${tracker}13:announce-listll${tracker.length}:${tracker}ee4:info`,
                  ),
                  info,
                  Buffer.from('e'),
                ]),
              );
              plan = value;
              events.push('register');
            },
            async read(value) {
              if (!plan || plan.attemptId !== value.attemptId) return undefined;
              return {
                client: snapshot(),
                proof: {
                  ...client,
                  attemptId: value.attemptId,
                  observedAtMs: now,
                  payloadWritesBlocked: true,
                  dispatcherFinal: true,
                  sourcePolicyEnforced: true,
                },
              };
            },
          },
          control: {
            read: async () => snapshot(),
            async post(command) {
              if (command.path.endsWith('setDownloadLimit')) {
                limit = Number(command.fields.limit);
                events.push('rate');
              } else if (command.path.endsWith('/start')) {
                if (!generation) throw new Error('Start before relocation');
                expect(limit).toBeGreaterThan(1);
                const payload = join(cacheRoot, generation, 'payload');
                if (received) {
                  if (!mirror) {
                    const publish = () => {
                      const prefix = readFileSync(received);
                      if (prefix.length > delivered) {
                        appendFileSync(payload, prefix.subarray(delivered));
                        delivered = prefix.length;
                      }
                    };
                    publish();
                    mirror = setInterval(publish, 100);
                  }
                } else await writeFile(payload, bytes.subarray(0, delivered));
                downloaded = true;
                running = true;
                events.push('retrieve');
              } else {
                running = false;
                events.push('pause');
              }
            },
          },
          inventory: async () => true,
          allocation: {
            ...files.allocationRoot(),
            storageId: client.storageId,
            hardBytes: 1024 ** 3,
            maximumPayloadBytes: bytes.length,
            generationOverheadBytes: 131_072,
          },
          relocate: async (_selected, row) => {
            const { blockBytes } = files.allocationRoot();
            expect(row.reservedBytes).toBe(
              Math.ceil(bytes.length / blockBytes) * blockBytes + 131_072,
            );
            generation = row.id;
            events.push('relocate');
            return true;
          },
          retire: async () => undefined,
        });
        const search = new SourceSearchRepository(db, () => now);
        const lease = search.claim(603);
        if (typeof lease !== 'string') throw new Error('Expected source lease');
        search.finish(603, lease, 'sources_found', [
          {
            reference,
            metainfoPath: '/1/download?link=private-token&file=movie',
            indexerId: 1,
            expectedBytes: bytes.length,
            seeders: 1,
            originalLanguage: 'fr',
          },
        ]);
        app = await buildApp({
          ...testAuthOptions,
          db,
          version: 'first-movie-test',
          tmdb: null,
          mediaRoot: join(root, 'library'),
          artworkDir: join(root, 'artwork'),
          transcodeDir: join(root, 'hls'),
          probe: async () => ({ durationSec: null, streams: [] }),
          transcoder: createTranscoder('ffmpeg'),
          retrieval: {
            ...movie,
            now: () => now,
            authorize: (principal) =>
              profiles.exists(principal.accountId, principal.profileId)
                ? { adult: true, group: 'household' }
                : undefined,
            settings: { ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 1_000_000 },
          },
        });
        await app.ready();
        const headers = { cookie: owner.cookie, origin: TEST_PUBLIC_URL };
        if (peer) {
          const helper = new URL('../../../../scripts/archive-sheet.mjs', import.meta.url).href;
          const { playSheet } = await import(helper);
          await playSheet(
            app,
            TEST_PUBLIC_URL,
            owner.cookie,
            profile.name,
            peer,
            () => delivered,
            bytes.length,
          );
          expect(events).toContain('retrieve');
          expect(delivered).toBe(bytes.length);
          return;
        }
        const demanded = await app.inject({
          method: 'POST',
          url: `/profiles/${profile.id}/retrieval/movies/603`,
          headers,
          payload: { consumerId: 'sheet_first_movie' },
        });
        expect(demanded.statusCode).toBe(202);
        expect(events).toEqual(
          expect.arrayContaining(['metainfo', 'register', 'relocate', 'rate', 'retrieve']),
        );
        const readiness = `/profiles/${profile.id}/retrieval/movies/603/readiness`;
        await app.inject({ url: readiness, headers });
        await movie.drainMedia();
        if (mode === 'late') {
          expect((await app.inject({ url: readiness, headers })).json()).not.toMatchObject({
            state: 'buffered',
          });
          if (!generation) throw new Error('Missing generation');
          delivered = bytes.length;
          await writeFile(join(cacheRoot, generation, 'payload'), bytes);
          await app.inject({ url: readiness, headers });
          await movie.drainMedia();
        }
        const prepared = await app.inject({ url: readiness, headers });
        expect(prepared.statusCode, prepared.body).toBe(200);
        expect(prepared.json()).toMatchObject({ state: 'buffered', fillRatio: 1 });
        if (!generation) throw new Error('Missing retrieved generation');
        const damaged = Buffer.from(bytes.subarray(0, delivered));
        damaged[0] = (damaged[0] ?? 0) ^ 1;
        await writeFile(join(cacheRoot, generation, 'payload'), damaged);
        const corrupted = await app.inject({ url: readiness, headers });
        expect(corrupted.statusCode).toBe(503);
        expect(corrupted.json()).toMatchObject({ state: 'unavailable' });
        expect(corrupted.json()).not.toMatchObject({ state: 'buffered' });
        await writeFile(join(cacheRoot, generation, 'payload'), bytes.subarray(0, delivered));
        expect((await app.inject({ url: readiness, headers })).json()).toMatchObject({
          state: 'buffered',
        });
        const opened = await app.inject({
          method: 'POST',
          url: `/profiles/${profile.id}/retrieval/movies/603/playback`,
          headers,
          payload: {},
        });
        expect(opened.statusCode, opened.body).toBe(201);
        const result = opened.json<{
          playback: { sessionId: string; url: string };
          subtitle: { url: string };
        }>();
        const captions = await app.inject({ url: result.subtitle.url, headers });
        expect(captions.statusCode).toBe(200);
        expect(captions.body).toContain('Bonjour, le film fonctionne.');
        const playlist = await app.inject({ url: result.playback.url, headers });
        expect(playlist.statusCode).toBe(200);
        expect(playlist.body).toContain('#EXTM3U');
        const segment = playlist.body.split('\n').find((line) => line.endsWith('.ts'));
        expect(segment).toBeDefined();
        if (!segment) throw new Error('Expected real video segment');
        const video = await app.inject({
          url: new URL(segment, 'http://localhost' + result.playback.url).pathname,
          headers,
        });
        expect(video.statusCode).toBe(200);
        expect(video.rawPayload.length).toBeGreaterThan(188);
        const check = join(root, 'result.ts');
        await writeFile(check, video.rawPayload);
        const decoded = JSON.parse(
          execFileSync(
            'ffprobe',
            ['-v', 'error', '-show_entries', 'stream=codec_name', '-of', 'json', check],
            { timeout: 10_000 },
          ).toString(),
        ) as { streams: { codec_name: string }[] };
        expect(decoded.streams.map((stream) => stream.codec_name)).toEqual(
          expect.arrayContaining(['h264', 'aac']),
        );
        if (mode === 'late') expect(captions.body).toContain('Fin du film.');
        if (mode === 'partial') {
          expect(delivered).toBeLessThan(bytes.length);
          expect((await readFile(join(cacheRoot, generation, 'payload'))).length).toBe(delivered);
        }
        expect(opened.body).not.toContain(cacheRoot);
        expect(opened.body).not.toContain(reference);
        expect(
          (
            await app.inject({
              method: 'DELETE',
              url: `/playback/sessions/${result.playback.sessionId}`,
              headers,
            })
          ).statusCode,
        ).toBe(204);
      } finally {
        clearInterval(mirror);
        if (app) await app.close();
        else await movie?.stop();
        files.close();
        db.$client.close();
        await rm(root, { recursive: true, force: true });
      }
    },
    120_000,
  );
});
