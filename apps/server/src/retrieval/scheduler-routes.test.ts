import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';
import type { FastifyInstance } from 'fastify';
import { buildApp } from '../app.js';
import { openDatabase } from '../db/index.js';
import { ProfileRepository } from '../profiles/repository.js';
import { createAccount, testAuthOptions, TEST_PUBLIC_URL } from '../test-fixtures.js';
import { DEFAULT_SCHEDULER_SETTINGS } from './scheduler.js';
import type { SchedulerControl, SchedulerEngine, SchedulerObservation } from './scheduler.js';

const resources: { app: FastifyInstance; db: ReturnType<typeof openDatabase>; dir: string }[] = [];
afterEach(async () => {
  for (const resource of resources.splice(0)) {
    await resource.app.close();
    resource.db.$client.close();
    await rm(resource.dir, { recursive: true, force: true });
  }
});

async function setup(configured = true) {
  const db = openDatabase(':memory:');
  const owner = createAccount(db);
  const viewer = createAccount(db, 'viewer', 'viewer');
  const profiles = new ProfileRepository(db);
  const profile = profiles.list(owner.userId)[0]!;
  const foreign = profiles.list(viewer.userId)[0]!;
  const dir = await mkdtemp(join(tmpdir(), 'pctv-scheduler-routes-'));
  const jobs = new Map<string, SchedulerObservation>();
  const controls: SchedulerControl[] = [];
  let adult = true;
  let now = Date.now();
  const inspect = vi.fn<SchedulerEngine['inspect']>(async () => ({
    complete: true,
    jobs: [...jobs.values()],
  }));
  const apply = vi.fn<SchedulerEngine['apply']>(async (commands) =>
    commands.map((control) => {
      controls.push(control);
      const observation: SchedulerObservation = {
        targetId: control.targetId,
        running: control.running,
        downloadLimitBytesPerSecond: control.downloadLimitBytesPerSecond,
        complete: false,
        startBufferFull: false,
        favouriteThirdFull: false,
        searchComplete: false,
        readySeekOffsets: [],
        failure: null,
      };
      jobs.set(control.targetId, observation);
      return { token: control.token, observation };
    }),
  );
  const app = await buildApp({
    ...testAuthOptions,
    db,
    version: 'test',
    tmdb: null,
    mediaRoot: dir,
    artworkDir: dir,
    transcodeDir: join(dir, 'hls'),
    probe: async () => ({ durationSec: null, streams: [] }),
    transcoder: () => {
      throw new Error('No FFmpeg in scheduler route tests');
    },
    scheduleTimer: { setInterval: () => 1, clearInterval: () => undefined },
    retrieval: configured
      ? {
          engine: { inspect, apply },
          now: () => now,
          authorize: (principal) =>
            profiles.exists(principal.accountId, principal.profileId)
              ? { adult, group: 'household' }
              : undefined,
          settings: { ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 1000 },
        }
      : null,
  });
  resources.push({ app, db, dir });
  await app.ready();
  const url = `/profiles/${profile.id}/retrieval/movies/603`;
  const consumer = `/profiles/${profile.id}/retrieval/consumers/sheet`;
  const headers = { cookie: owner.cookie, origin: TEST_PUBLIC_URL };
  return {
    app,
    db,
    owner,
    viewer,
    foreign,
    profile,
    jobs,
    controls,
    inspect,
    apply,
    url,
    consumer,
    headers,
    advance: (amount: number) => {
      now += amount;
    },
    setAdult: (value: boolean) => {
      adult = value;
    },
    post: (path = url, payload: Record<string, unknown> = { consumerId: 'sheet' }) =>
      app.inject({
        method: 'POST',
        url: path,
        headers,
        payload,
      }),
  };
}

it('deduplicates sheet opens without wishes or attempts and raises only early-play priority', async () => {
  const h = await setup();
  expect((await h.post()).statusCode).toBe(202);
  expect((await h.post()).json()).toMatchObject({ state: 'retrieving' });
  expect(h.jobs.size).toBe(1);
  expect(h.db.$client.prepare('SELECT count(*) AS n FROM preparation_targets').get()).toEqual({
    n: 1,
  });
  for (const table of ['wishlist', 'preparation_interests', 'preparation_attempts'])
    expect(h.db.$client.prepare(`SELECT count(*) AS n FROM ${table}`).get()).toEqual({ n: 0 });
  expect((await h.post(`${h.url}/play-intent`)).statusCode).toBe(202);
  expect(h.controls.at(-1)?.intent).toBe('early_play');
  const status = await h.app.inject({ url: h.consumer, headers: h.headers });
  expect(status.json()).toEqual({ state: 'retrieving', reason: null, retryAtMs: null });
  expect(status.body).not.toContain(h.controls[0]!.targetId);
});

it('denies anonymous, cross-site, foreign-profile and non-adult requests before target creation', async () => {
  const h = await setup();
  expect(
    (await h.app.inject({ method: 'POST', url: h.url, payload: { consumerId: 'sheet' } }))
      .statusCode,
  ).toBe(401);
  expect(
    (
      await h.app.inject({
        method: 'POST',
        url: h.url,
        headers: { cookie: h.owner.cookie, origin: 'https://other.invalid' },
        payload: { consumerId: 'sheet' },
      })
    ).statusCode,
  ).toBe(403);
  expect((await h.post(h.url.replace(h.profile.id, h.foreign.id))).statusCode).toBe(404);
  h.setAdult(false);
  expect((await h.post()).statusCode).toBe(403);
  expect(h.inspect).not.toHaveBeenCalled();
  expect(h.db.$client.prepare('SELECT count(*) AS n FROM preparation_demands').get()).toEqual({
    n: 0,
  });
});

it('rejects source/priority injection, invalid identities and consumer retargeting', async () => {
  const h = await setup();
  for (const payload of [
    { consumerId: 'sheet', intent: 'playback' },
    { consumerId: 'sheet', source: 'https://source.invalid' },
    { consumerId: '../other' },
    {},
  ])
    expect((await h.post(h.url, payload)).statusCode).toBe(400);
  expect((await h.post(h.url.replace('603', '0'))).statusCode).toBe(400);
  expect((await h.post()).statusCode).toBe(202);
  expect((await h.post(h.url.replace('603', '604'))).statusCode).toBe(400);
  expect(h.jobs.size).toBe(1);
  expect(h.db.$client.prepare('SELECT count(*) AS n FROM preparation_targets').get()).toEqual({
    n: 1,
  });
  expect(h.db.$client.prepare('SELECT count(*) AS n FROM preparation_demands').get()).toEqual({
    n: 1,
  });
});

it('isolates consumer status and retry, and closes demand without deleting bytes', async () => {
  const h = await setup();
  await h.post();
  const foreign = h.consumer.replace(h.profile.id, h.foreign.id);
  expect(
    (await h.app.inject({ url: foreign, headers: { cookie: h.viewer.cookie } })).statusCode,
  ).toBe(404);
  expect((await h.post(`${foreign}/retry`)).statusCode).toBe(404);
  expect((await h.post(`${h.consumer}/retry`, undefined)).statusCode).toBe(400);
  expect(
    (await h.app.inject({ method: 'POST', url: `${h.consumer}/retry`, headers: h.headers }))
      .statusCode,
  ).toBe(200);
  h.setAdult(false);
  expect(
    (await h.app.inject({ method: 'POST', url: `${h.consumer}/retry`, headers: h.headers }))
      .statusCode,
  ).toBe(403);
  expect(
    (await h.app.inject({ method: 'DELETE', url: h.consumer, headers: h.headers })).statusCode,
  ).toBe(204);
  expect([...h.jobs.values()].every((job) => !job.running)).toBe(true);
  expect(h.jobs.size).toBe(1);
  expect((await h.app.inject({ url: h.consumer, headers: h.headers })).statusCode).toBe(404);
});

it('reports missing runtime configuration without creating durable demand', async () => {
  const h = await setup(false);
  expect((await h.post()).json()).toEqual({
    state: 'not_configured',
    reason: null,
    retryAtMs: null,
  });
  expect(h.db.$client.prepare('SELECT count(*) AS n FROM preparation_demands').get()).toEqual({
    n: 0,
  });
  expect(h.apply).not.toHaveBeenCalled();
});

it('renews only an owned unexpired browser consumer without creating a new demand', async () => {
  const h = await setup();
  await h.post();
  h.advance(59_000);
  expect(
    (await h.app.inject({ method: 'POST', url: `${h.consumer}/heartbeat`, headers: h.headers }))
      .statusCode,
  ).toBe(204);
  expect(
    (
      await h.app.inject({
        method: 'POST',
        url: `${h.consumer}/heartbeat`,
        headers: { cookie: h.viewer.cookie, origin: TEST_PUBLIC_URL },
      })
    ).statusCode,
  ).toBe(404);
  h.advance(60_000);
  expect(
    (await h.app.inject({ method: 'POST', url: `${h.consumer}/heartbeat`, headers: h.headers }))
      .statusCode,
  ).toBe(404);
  expect((await h.app.inject({ url: h.consumer, headers: h.headers })).statusCode).toBe(404);
  expect(h.db.$client.prepare('SELECT count(*) AS n FROM preparation_targets').get()).toEqual({
    n: 1,
  });
});

it('refuses excess pending consumers before creating more durable targets', async () => {
  const h = await setup();
  for (let index = 0; index < 64; index += 1) {
    const response = await h.post(h.url.replace('603', String(index + 1)), {
      consumerId: `sheet_${index}`,
    });
    expect(response.statusCode).toBe(202);
  }
  const response = await h.post(h.url, { consumerId: 'excess' });
  expect(response.statusCode).toBe(429);
  expect(response.headers['retry-after']).toBe('1');
  expect(response.json()).toMatchObject({ state: 'busy' });
  for (const table of ['preparation_demands', 'preparation_targets'])
    expect(h.db.$client.prepare(`SELECT count(*) AS n FROM ${table}`).get()).toEqual({ n: 64 });
});

it('stops owned retrievals when the application closes', async () => {
  const h = await setup();
  await h.post();
  await h.app.close();
  expect(h.controls.at(-1)?.running).toBe(false);
});
