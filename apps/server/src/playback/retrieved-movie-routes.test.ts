import { createHash, randomUUID } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Writable } from 'node:stream';
import { afterEach, expect, it, vi } from 'vitest';
import { buildApp } from '../app.js';
import { openDatabase } from '../db/index.js';
import { preparationAttempts, retrievalCachePins } from '../db/schema.js';
import { ProfileRepository } from '../profiles/repository.js';
import { createAccount, testAuthOptions, TEST_PUBLIC_URL } from '../test-fixtures.js';
import { openCacheFiles } from '../retrieval/cache-files.js';
import { CacheRepository } from '../retrieval/cache-repository.js';
import { RetrievalCache } from '../retrieval/cache.js';
import { fingerprintPreparationLayout } from '../retrieval/verified-ranges.js';
import { MovieRetrievalTargetRepository } from '../retrieval/target-repository.js';
import { DEFAULT_SCHEDULER_SETTINGS } from '../retrieval/scheduler.js';
import type { SchedulerEngine, SchedulerObservation } from '../retrieval/scheduler.js';
import type { Transcoder } from './transcoder.js';
import type { RetrievedMovieObservation } from './retrieved-movie-playback.js';
import { RetrievedMoviePlayback } from './retrieved-movie-playback.js';
import { RetrievedMovieRepository } from './retrieved-movie-repository.js';
import type { SessionManager } from './session-manager.js';

const cleanup: Array<() => Promise<void>> = [];
afterEach(async () => {
  for (const close of cleanup.splice(0)) await close();
  vi.restoreAllMocks();
});
const reference = Buffer.from('abcdefghijklmnop');
const layout = {
  fileSize: reference.length,
  pieceSize: 4,
  pieceHashes: ['abcd', 'efgh', 'ijkl', 'mnop'].map((part) =>
    createHash('sha1').update(part).digest('hex'),
  ),
};
const captions = 'WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nBonjour\n';

async function fixture(configured = true) {
  const dir = mkdtempSync(join(tmpdir(), 'pctv-retrieved-playback-'));
  const root = join(dir, 'cache');
  mkdirSync(root);
  const files = openCacheFiles(root, null, 65_536);
  const db = openDatabase(':memory:');
  const owner = createAccount(db);
  const viewer = createAccount(db, 'viewer', 'viewer');
  const profiles = new ProfileRepository(db);
  const profile = profiles.list(owner.userId)[0]!;
  const other = profiles.list(viewer.userId)[0]!;
  const targetId = new MovieRetrievalTargetRepository(db).ensureMovie(603);
  const attemptId = randomUUID();
  const at = new Date().toISOString();
  db.insert(preparationAttempts)
    .values({
      id: attemptId,
      targetId,
      backend: 'fixture',
      state: 'accepted',
      upstreamReference: 'private-transfer',
      createdAt: at,
      updatedAt: at,
    })
    .run();
  const repository = new CacheRepository(db, files);
  const logger = { warn: vi.fn() };
  const cache = new RetrievalCache(
    repository,
    {
      observe: async (binding) => ({ ...binding, vpnReady: true, layout, completedPieces: [0] }),
      retire: async () => {
        throw new Error('No eviction in playback fixtures');
      },
    },
    logger,
  );
  const allocated = await cache.admit({
    attemptId,
    backend: 'fixture',
    upstreamReference: 'private-transfer',
    sourceId: 'private-source',
    layoutFingerprint: fingerprintPreparationLayout(layout),
    expectedBytes: layout.fileSize,
    reservedBytes: 262144,
    priority: 1,
  });
  if (allocated.state !== 'admitted') throw new Error('Expected fixture admission');
  const payload = join(root, allocated.generation.id, 'payload');
  writeFileSync(payload, reference);
  let adult = true;
  let now = Date.now();
  let observation: RetrievedMovieObservation | undefined;
  const movieRepository = new RetrievedMovieRepository(db);
  const binding = movieRepository.find(603);
  if (!binding) throw new Error('Expected durable fixture binding');
  observation = {
    ...binding,
    layout,
    durationSec: 60,
    measuredBitsPerSec: 1000,
    observedAtMs: now,
    vpnReady: true,
    container: 'mp4',
    frontIndexed: true,
    encrypted: false,
    media: {
      originalLanguage: 'fr',
      streams: [
        { type: 'video', codec: 'h264', height: 720, width: 1280, language: null },
        { type: 'audio', codec: 'aac', height: null, width: null, language: 'fra' },
      ],
    },
    frenchCaptions: { complete: true, text: captions },
  };
  const inspect = vi.fn(async () => observation);
  const options = { cache, repository, files, inspect };
  const jobs = new Map<string, SchedulerObservation>();
  const engine: SchedulerEngine = {
    inspect: async () => ({ complete: true, jobs: [...jobs.values()] }),
    apply: async (commands) =>
      commands.map((control) => {
        const observed: SchedulerObservation = {
          targetId: control.targetId,
          running: control.running,
          downloadLimitBytesPerSecond: control.downloadLimitBytesPerSecond,
          failure: null,
          complete: false,
          startBufferFull: true,
          favouriteThirdFull: false,
          searchComplete: true,
          readySeekOffsets: [],
        };
        jobs.set(control.targetId, observed);
        return { token: control.token, observation: observed };
      }),
  };
  const feeds: Promise<void>[] = [];
  /** Exit code each fake decoder saw: null when its verified input refused to feed it. */
  const exits: (number | null)[] = [];
  const transcoder = vi.fn<Transcoder>((args, onExit, input) => {
    writeFileSync(args.at(-1) ?? '', '#EXTM3U\n');
    const abort = new AbortController();
    const feeding = input
      ? input(
          new Writable({
            write(_chunk, _encoding, done) {
              done();
            },
          }),
          abort.signal,
        )
      : Promise.resolve();
    const settled = feeding.then(
      () => {
        exits.push(0);
        onExit(0, '');
      },
      () => {
        exits.push(null);
        onExit(null, 'Verified input unavailable');
      },
    );
    feeds.push(settled);
    return {
      kill: () => {
        abort.abort();
      },
      settled,
    };
  });
  const authorize = (principal: { accountId: string; profileId: string }) =>
    profiles.exists(principal.accountId, principal.profileId)
      ? { adult, group: 'household' as const }
      : undefined;
  const app = await buildApp({
    ...testAuthOptions,
    db,
    version: 'test',
    tmdb: null,
    mediaRoot: join(dir, 'media'),
    artworkDir: join(dir, 'artwork'),
    transcodeDir: join(dir, 'hls'),
    transcoder,
    probe: async () => ({ durationSec: null, streams: [] }),
    retrieval: configured
      ? {
          engine,
          authorize,
          now: () => now,
          settings: { ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 1000 },
          playback: options,
        }
      : null,
    scheduleTimer: { setInterval: () => 1, clearInterval: () => undefined },
  });
  await app.ready();
  cleanup.push(async () => {
    await app.close();
    await Promise.all(feeds);
    await cache.stop();
    files.close();
    db.$client.close();
    rmSync(dir, { recursive: true, force: true });
  });
  const headers = { cookie: owner.cookie, origin: TEST_PUBLIC_URL };
  const url = `/profiles/${profile.id}/retrieval/movies/603/playback`;
  return {
    app,
    db,
    owner,
    viewer,
    profile,
    other,
    headers,
    url,
    payload,
    cache,
    jobs,
    inspect,
    options,
    binding,
    authorize,
    logger,
    transcoder,
    feeds,
    exits,
    setAdult: (value: boolean) => {
      adult = value;
    },
    advance: (amount: number) => {
      now += amount;
    },
    change: (change: Partial<RetrievedMovieObservation>) => {
      if (!observation) throw new Error('Missing fixture observation');
      observation = { ...observation, ...change };
    },
    post: (path = url, body: Record<string, unknown> = {}) =>
      app.inject({ method: 'POST', url: path, headers, payload: body }),
  };
}

it('opens an authenticated HLS session from real verified cache and serves owned complete captions', async () => {
  const h = await fixture();
  const response = await h.post();
  expect(response.statusCode).toBe(201);
  const result = response.json<{
    state: string;
    playback: { sessionId: string; url: string };
    subtitle: { url: string };
  }>();
  expect(result.state).toBe('ready');
  const subtitle = await h.app.inject({ url: result.subtitle.url, headers: h.headers });
  expect(subtitle.statusCode).toBe(200);
  expect(subtitle.headers['content-type']).toBe('text/vtt; charset=utf-8');
  expect(subtitle.body).toBe(captions);
  expect(
    (await h.app.inject({ url: result.subtitle.url, headers: { cookie: h.viewer.cookie } }))
      .statusCode,
  ).toBe(404);
  expect((await h.app.inject({ url: result.playback.url, headers: h.headers })).statusCode).toBe(
    200,
  );
  for (const secret of ['private-transfer', 'private-source', h.binding.generationId, h.payload])
    expect(response.body).not.toContain(secret);
  await Promise.all(h.feeds);
  expect(h.exits).toEqual([0]);
  expect(h.db.select().from(retrievalCachePins).all()).toHaveLength(1);
  const closed = await h.app.inject({
    method: 'DELETE',
    url: `/playback/sessions/${result.playback.sessionId}`,
    headers: h.headers,
  });
  expect(closed.statusCode).toBe(204);
  expect(h.db.select().from(retrievalCachePins).all()).toHaveLength(0);
  expect([...h.jobs.values()].every((job) => !job.running)).toBe(true);
});

it('observes verified readiness without opening a decoder, playback pin or scheduler consumer', async () => {
  const h = await fixture();
  const url = h.url.replace('/playback', '/readiness');
  const response = await h.app.inject({ url, headers: h.headers });
  expect(response.statusCode).toBe(200);
  expect(response.json()).toMatchObject({ state: 'buffered', fillRatio: 1 });
  expect(response.body).not.toContain(h.binding.generationId);
  expect(h.transcoder).not.toHaveBeenCalled();
  expect(h.jobs.size).toBe(0);
  expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
});

it('keeps progress verified in this epoch but refuses tampered bytes at delivery', async () => {
  const h = await fixture();
  const url = h.url.replace('/playback', '/readiness');
  expect((await h.app.inject({ url, headers: h.headers })).json()).toMatchObject({
    state: 'buffered',
  });
  writeFileSync(h.payload, Buffer.alloc(reference.length));
  const kept = await h.app.inject({ url, headers: h.headers });
  expect(kept.json()).toMatchObject({ state: 'buffered', fillRatio: 1 });
  expect((await h.post()).statusCode).toBe(201);
  await Promise.all(h.feeds);
  expect(h.exits).toEqual([null]);
});

it('denies authentication, CSRF, foreign profiles and non-adult accounts before inspecting media', async () => {
  const h = await fixture();
  expect((await h.app.inject({ method: 'POST', url: h.url })).statusCode).toBe(401);
  expect(
    (
      await h.app.inject({
        method: 'POST',
        url: h.url,
        headers: { cookie: h.owner.cookie, origin: 'https://other.invalid' },
      })
    ).statusCode,
  ).toBe(403);
  expect((await h.post(h.url.replace(h.profile.id, h.other.id))).statusCode).toBe(404);
  h.setAdult(false);
  expect((await h.post()).statusCode).toBe(403);
  expect(h.inspect).not.toHaveBeenCalled();
  expect(h.transcoder).not.toHaveBeenCalled();
});

it('rejects browser-supplied source, generation, readiness and partial seek fields', async () => {
  const h = await fixture();
  for (const body of [
    { source: 'https://source.invalid' },
    { generationId: h.binding.generationId },
    { ready: true },
    { startSec: 1 },
    { audioIndex: -1 },
  ])
    expect((await h.post(h.url, body)).statusCode).toBe(400);
  expect(h.inspect).not.toHaveBeenCalled();
});

it('returns a filling state for unverified bytes without starting a decoder', async () => {
  const h = await fixture();
  writeFileSync(h.payload, Buffer.alloc(reference.length));
  const response = await h.post();
  expect(response.statusCode).toBe(202);
  expect(response.json()).toMatchObject({ state: 'waiting', fillRatio: 0 });
  expect(h.transcoder).not.toHaveBeenCalled();
  expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
});

it.each([
  { frontIndexed: false },
  { encrypted: true },
  { container: 'other' as const },
  { frenchCaptions: null },
  { frenchCaptions: { complete: false, text: captions } },
  { frenchCaptions: { complete: true, text: 'not captions' } },
])('refuses unsupported or unqualified progressive media %j', async (change) => {
  const h = await fixture();
  h.change(change);
  expect((await h.post()).statusCode).toBe(422);
  expect(h.transcoder).not.toHaveBeenCalled();
});

it('rejects stale/foreign observations and unavailable VPN rather than starting a session', async () => {
  const h = await fixture();
  h.advance(5001);
  expect((await h.post()).statusCode).toBe(503);
  h.advance(-5001);
  h.change({ generationId: 'other' });
  expect((await h.post()).statusCode).toBe(503);
  h.change({ generationId: h.binding.generationId, vpnReady: false });
  expect((await h.post()).json()).toMatchObject({ state: 'vpn_unavailable' });
  expect(h.transcoder).not.toHaveBeenCalled();
});

it('rechecks policy and accepted-attempt ownership after asynchronous inspection', async () => {
  const revoked = await fixture();
  const inspectRevoked = revoked.inspect.getMockImplementation();
  revoked.inspect.mockImplementation(async () => {
    const result = await inspectRevoked?.();
    revoked.setAdult(false);
    return result;
  });
  expect((await revoked.post()).statusCode).toBe(403);
  expect(revoked.transcoder).not.toHaveBeenCalled();
  const retired = await fixture();
  const inspectRetired = retired.inspect.getMockImplementation();
  retired.inspect.mockImplementation(async () => {
    const result = await inspectRetired?.();
    retired.db.$client
      .prepare(
        'UPDATE preparation_attempts SET state = ?, retirement_reason = ?, updated_at = ? WHERE id = ?',
      )
      .run('retired', 'finished', new Date().toISOString(), retired.binding.attemptId);
    return result;
  });
  expect((await retired.post()).statusCode).toBe(503);
  expect(retired.transcoder).not.toHaveBeenCalled();
});

it('withdraws an existing session on the next request after adult policy revocation', async () => {
  const h = await fixture();
  const started = (await h.post()).json<{ subtitle: { url: string } }>();
  h.setAdult(false);
  expect((await h.app.inject({ url: started.subtitle.url, headers: h.headers })).statusCode).toBe(
    404,
  );
  await h.app.close();
  expect(h.db.select().from(retrievalCachePins).all()).toEqual([]);
  expect([...h.jobs.values()].every((job) => !job.running)).toBe(true);
});

it('keeps configuration absence explicit and does not create missing-movie demand', async () => {
  const disabled = await fixture(false);
  expect((await disabled.post()).json()).toEqual({
    state: 'not_configured',
    fillRatio: 0,
    retryAtMs: null,
  });
  expect(disabled.inspect).not.toHaveBeenCalled();
  const h = await fixture();
  expect((await h.post(h.url.replace('603', '604'))).json()).toMatchObject({ state: 'waiting' });
  expect(h.inspect).not.toHaveBeenCalled();
});

it('retains the single admission slot after caller cancellation until its inspector settles', async () => {
  const h = await fixture();
  let release: (value: RetrievedMovieObservation | undefined) => void = () => undefined;
  const gate = new Promise<RetrievedMovieObservation | undefined>((resolve) => {
    release = resolve;
  });
  const inspect = vi.fn(async () => gate);
  const sessions: Pick<SessionManager, 'open' | 'close'> = { open: vi.fn(), close: vi.fn() };
  const service = new RetrievedMoviePlayback(
    { ...h.options, inspect },
    { find: () => h.binding },
    sessions,
    { canRequest: () => true, request: vi.fn(), close: vi.fn() },
    h.authorize,
    h.logger,
  );
  const abort = new AbortController();
  const opening = service.open(
    { userId: h.owner.userId, role: 'owner' },
    h.profile.id,
    603,
    0,
    abort.signal,
  );
  abort.abort();
  expect(await opening).toMatchObject({ state: 'unavailable' });
  expect(
    await service.open({ userId: h.owner.userId, role: 'owner' }, h.profile.id, 603, 0),
  ).toMatchObject({ state: 'busy' });
  expect(inspect).toHaveBeenCalledTimes(1);
  release(undefined);
  expect(await service.stop()).toBe(true);
  expect(sessions.open).not.toHaveBeenCalled();
});

const readinessPath = (h: { url: string }) => h.url.replace('/playback', '/readiness');

it.each([
  ['a non-numeric movie id', '/retrieval/movies/abc/'],
  ['a zero movie id', '/retrieval/movies/0/'],
  ['a fractional movie id', '/retrieval/movies/1.5/'],
  ['a movie id above 2^31-1', '/retrieval/movies/2147483648/'],
])('rejects %s with 400 before any profile or media lookup', async (_name, fragment) => {
  const h = await fixture();
  const base = `/profiles/${h.profile.id}`;
  const post = await h.post(`${base}${fragment}playback`);
  const get = await h.app.inject({ url: `${base}${fragment}readiness`, headers: h.headers });
  expect([post.statusCode, get.statusCode]).toEqual([400, 400]);
  expect(post.json()).toMatchObject({ error: 'invalid_request' });
  expect(h.inspect).not.toHaveBeenCalled();
});

it('rejects a profile id outside the allowed alphabet', async () => {
  const h = await fixture();
  const response = await h.post('/profiles/a%20b/retrieval/movies/603/playback');
  expect(response.statusCode).toBe(400);
  expect(h.inspect).not.toHaveBeenCalled();
});

it('applies the same ownership and policy refusals to the readiness probe', async () => {
  const h = await fixture();
  const url = readinessPath(h);
  expect((await h.app.inject({ url })).statusCode).toBe(401);
  expect(
    (await h.app.inject({ url: url.replace(h.profile.id, h.other.id), headers: h.headers }))
      .statusCode,
  ).toBe(404);
  expect(
    (
      await h.app.inject({
        url: url.replace(h.profile.id, 'unknown-profile'),
        headers: h.headers,
      })
    ).json(),
  ).toMatchObject({ error: 'profile_not_found' });
  h.setAdult(false);
  const refused = await h.app.inject({ url, headers: h.headers });
  expect(refused.statusCode).toBe(403);
  expect(refused.json()).toMatchObject({ error: 'forbidden' });
  expect(h.inspect).not.toHaveBeenCalled();
});

it('never lets a browser body reach the readiness probe', async () => {
  const h = await fixture();
  // Fastify drops the body of a GET before the handler: no field can steer the probe.
  const response = await h.app.inject({
    method: 'GET',
    url: readinessPath(h),
    headers: h.headers,
    payload: { audioIndex: 99, source: 'https://source.invalid' },
  });
  expect(response.statusCode).toBe(200);
  expect(response.json()).toMatchObject({ state: 'buffered' });
  expect(h.inspect).toHaveBeenCalledTimes(1);
});

it.each([
  [0, 201],
  [99, 422],
])('accepts audio index %i at the bounds of the schema (status %i)', async (audioIndex, status) => {
  const h = await fixture();
  expect((await h.post(h.url, { audioIndex })).statusCode).toBe(status);
  const over = await h.post(h.url, { audioIndex: 100 });
  expect(over.statusCode).toBe(400);
  expect((await h.post(h.url, { audioIndex: 1.5 })).statusCode).toBe(400);
  expect((await h.post(h.url, { audioIndex: '0' })).statusCode).toBe(400);
});

it('answers unsupported media with 422 and no retry hint', async () => {
  const h = await fixture();
  h.change({ container: 'other' });
  const response = await h.post();
  expect(response.statusCode).toBe(422);
  expect(response.headers['retry-after']).toBeUndefined();
});

it.each([
  ['unavailable', 'stale', 503],
  ['busy', 'slot', 503],
] as const)(
  'asks the player to retry after 1 s when the answer is %s',
  async (state, _case, status) => {
    const h = await fixture();
    vi.spyOn(RetrievedMoviePlayback.prototype, 'open').mockResolvedValue({
      state,
      fillRatio: 0,
      retryAtMs: null,
    });
    vi.spyOn(RetrievedMoviePlayback.prototype, 'readiness').mockResolvedValue({
      state,
      fillRatio: 0,
      retryAtMs: null,
    });
    const post = await h.post();
    const get = await h.app.inject({ url: readinessPath(h), headers: h.headers });
    for (const response of [post, get]) {
      expect(response.statusCode).toBe(status);
      expect(response.headers['retry-after']).toBe('1');
      expect(response.json()).toMatchObject({ state });
    }
  },
);

it.each([
  ['waiting', 202],
  ['vpn_unavailable', 503],
  ['source_unavailable', 503],
] as const)(
  'maps the %s answer to HTTP %i without leaking it as success',
  async (state, status) => {
    const h = await fixture();
    vi.spyOn(RetrievedMoviePlayback.prototype, 'open').mockResolvedValue({
      state,
      fillRatio: 0.5,
      retryAtMs: 42,
    });
    const response = await h.post();
    expect(response.statusCode).toBe(status);
    expect(response.headers['retry-after']).toBeUndefined();
    expect(response.json()).toEqual({ state, fillRatio: 0.5, retryAtMs: 42 });
  },
);

it('answers 403 forbidden when the service refuses the principal after the route check', async () => {
  const h = await fixture();
  vi.spyOn(RetrievedMoviePlayback.prototype, 'open').mockResolvedValue({
    state: 'not_allowed',
    fillRatio: 0,
    retryAtMs: null,
  });
  const response = await h.post();
  expect(response.statusCode).toBe(403);
  expect(response.json()).toMatchObject({ error: 'forbidden' });
});

it.each(['open', 'readiness'] as const)(
  'logs and answers a generic 503 when %s throws unexpectedly',
  async (method) => {
    const h = await fixture();
    vi.spyOn(RetrievedMoviePlayback.prototype, method).mockRejectedValue(
      new Error('secret internal detail /var/cache/private-source'),
    );
    const response =
      method === 'open'
        ? await h.post()
        : await h.app.inject({ url: readinessPath(h), headers: h.headers });
    expect(response.statusCode).toBe(503);
    expect(response.json()).toMatchObject({ error: 'internal' });
    expect(response.body).not.toContain('secret internal detail');
    expect(response.body).not.toContain('private-source');
  },
);

it('aborts the admission signal when the client disconnects mid-request', async () => {
  const h = await fixture();
  let seen: AbortSignal | undefined;
  let release: (value: RetrievedMovieObservation | undefined) => void = () => undefined;
  const started = new Promise<void>((resolve) => {
    h.inspect.mockImplementation(async (...args: unknown[]) => {
      seen = args[1] instanceof AbortSignal ? args[1] : undefined;
      resolve();
      return new Promise<RetrievedMovieObservation | undefined>((done) => {
        release = done;
      });
    });
  });
  await h.app.listen({ port: 0, host: '127.0.0.1' });
  const address = h.app.server.address();
  if (!address || typeof address === 'string') throw new Error('Expected a TCP address');
  const client = new AbortController();
  const request = fetch(`http://127.0.0.1:${address.port}${h.url}`, {
    method: 'POST',
    headers: { ...h.headers, 'content-type': 'application/json' },
    body: '{}',
    signal: client.signal,
  }).catch(() => undefined);
  await started;
  expect(seen?.aborted).toBe(false);
  client.abort();
  await request;
  await vi.waitFor(() => {
    expect(seen?.aborted).toBe(true);
  });
  release(undefined);
});
