import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';
import type { FastifyInstance } from 'fastify';
import { buildApp } from '../app.js';
import { openDatabase } from '../db/index.js';
import { ProfileRepository } from '../profiles/repository.js';
import { createTmdbClient } from '../metadata/tmdb-client.js';
import { createAccount, testAuthOptions } from '../test-fixtures.js';
import { SourceSearchRepository } from './source-search-repository.js';
import { loggerOptions } from '../logging.js';
import type { NativeSearchTransport } from '../retrieval/native-search-transport.js';

const LOCATOR = '0123456789abcdef0123456789abcdef';

const resources: { app: FastifyInstance; db: ReturnType<typeof openDatabase>; dir: string }[] = [];
afterEach(async () => {
  for (const item of resources.splice(0)) {
    await item.app.close();
    item.db.$client.close();
    await rm(item.dir, { recursive: true, force: true });
  }
});

async function setup(configured = true) {
  const db = openDatabase(':memory:');
  const owner = createAccount(db);
  const viewer = createAccount(db, 'viewer', 'viewer');
  const profiles = new ProfileRepository(db);
  const profile = profiles.list(owner.userId)[0]!;
  const otherProfile = profiles.list(viewer.userId)[0]!;
  const dir = await mkdtemp(join(tmpdir(), 'pctv-search-routes-'));
  const logs: string[] = [];
  const upstream = vi.fn<typeof globalThis.fetch>(async (input) => {
    const url = new URL(String(input));
    if (url.hostname === 'api.themoviedb.org')
      return Response.json(
        url.pathname.includes('/movie/603')
          ? { id: 603, title: 'Synthetic film', imdb_id: 'tt0133093', original_language: 'en' }
          : { results: [] },
      );
    return Response.json({ results: [] });
  });
  // The engine relays Prowlarr (ADR-0049): the server only sees the closed projection and a locator.
  const listIndexers = vi.fn<NativeSearchTransport['listIndexers']>(async () => ({
    indexers: [{ id: 1, enable: true, protocol: 'torrent' }],
    statuses: [],
  }));
  const searchRelay = vi.fn<NativeSearchTransport['search']>(async () => [
    {
      guid: 'PRIVATE-source',
      indexerId: 1,
      imdbId: 133093,
      tmdbId: 603,
      protocol: 'torrent',
      size: 100,
      seeders: 12,
      infoHash: 'a'.repeat(40),
      infoUrl: null,
      categories: [{ id: 2000 }],
      locator: LOCATOR,
    },
  ]);
  const readMetainfo = vi.fn<NativeSearchTransport['readMetainfo']>(async () => undefined);
  const relay = { listIndexers, search: searchRelay, readMetainfo };
  const app = await buildApp({
    ...testAuthOptions,
    db,
    version: 'test',
    tmdb: createTmdbClient({ apiKey: 'synthetic-token', language: 'en-US', fetch: upstream }),
    search: configured ? relay : null,
    mediaRoot: dir,
    artworkDir: dir,
    transcodeDir: join(dir, 'hls'),
    probe: async () => ({ durationSec: null, streams: [] }),
    transcoder: () => {
      throw new Error('No FFmpeg in source search tests');
    },
    logger: {
      ...loggerOptions('info'),
      stream: {
        write: (line: string) => {
          logs.push(line);
        },
      },
    },
  });
  resources.push({ app, db, dir });
  await app.ready();
  upstream.mockClear();
  const calls = () =>
    upstream.mock.calls.length +
    listIndexers.mock.calls.length +
    searchRelay.mock.calls.length +
    readMetainfo.mock.calls.length;
  const url = `/profiles/${profile.id}/retrieval/movies/603/search`;
  return {
    app,
    db,
    owner,
    viewer,
    profile,
    otherProfile,
    upstream,
    relay,
    calls,
    logs,
    url,
    post: () => app.inject({ method: 'POST', url, headers: { cookie: owner.cookie } }),
  };
}

it('searches a non-wishlisted film through the real application and exposes only provisional status', async () => {
  const h = await setup();
  const first = await h.post();
  expect(first.statusCode).toBe(200);
  expect(first.headers['content-type']).toMatch(/^application\/json\b/);
  expect(first.json()).toMatchObject({ state: 'sources_found', candidateCount: 1 });
  expect(new SourceSearchRepository(h.db).candidates(603)).toMatchObject([
    { metainfoPath: LOCATOR },
  ]);
  expect(h.db.$client.prepare('SELECT count(*) AS n FROM wishlist').get()).toEqual({ n: 0 });
  expect(h.db.$client.prepare('SELECT count(*) AS n FROM preparation_attempts').get()).toEqual({
    n: 0,
  });
  const count = h.calls();
  const second = await h.post();
  expect(second.json()).toEqual(first.json());
  const observed = await h.app.inject({ url: h.url, headers: { cookie: h.owner.cookie } });
  expect(observed.json()).toEqual(first.json());
  expect(h.calls()).toBe(count);
  expect(first.body).not.toContain('PRIVATE');
  expect(first.body).not.toContain('a'.repeat(40));
  expect(first.body).not.toContain(LOCATOR);
  const events = h.logs.filter((line) => line.includes('discovery.sheet.')).join('');
  expect(events).toContain('discovery.sheet.checked');
  expect(events).not.toContain('PRIVATE');
  expect(events).not.toContain('Synthetic film');
  expect(events).not.toContain(LOCATOR);
});

it('enforces authentication, cross-site request protection and profile ownership before source IO', async () => {
  const h = await setup();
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
  expect(
    (await h.app.inject({ method: 'POST', url: h.url, headers: { cookie: h.viewer.cookie } }))
      .statusCode,
  ).toBe(404);
  expect(
    (await h.app.inject({ url: h.url, headers: { cookie: h.viewer.cookie } })).statusCode,
  ).toBe(404);
  expect(h.calls()).toBe(0);
  const viewerOwn = h.url.replace(h.profile.id, h.otherProfile.id);
  expect(
    (
      await h.app.inject({ method: 'POST', url: viewerOwn, headers: { cookie: h.viewer.cookie } })
    ).json().state,
  ).toBe('sources_found');
});

it('coalesces simultaneous opens from two authorized profiles', async () => {
  const h = await setup();
  const [one, two] = await Promise.all([
    h.post(),
    h.app.inject({
      method: 'POST',
      url: h.url.replace(h.profile.id, h.otherProfile.id),
      headers: { cookie: h.viewer.cookie },
    }),
  ]);
  expect(one.json()).toEqual(two.json());
  expect(h.relay.search).toHaveBeenCalledTimes(1);
});

it.each(['0', '-1', '1.5', '2147483648', 'abc'])(
  'rejects invalid movie id %s and all client payloads before external IO',
  async (id) => {
    const h = await setup();
    expect(
      (
        await h.app.inject({
          method: 'POST',
          url: h.url.replace('/603/', `/${id}/`),
          headers: { cookie: h.owner.cookie },
        })
      ).statusCode,
    ).toBe(400);
    expect(
      (
        await h.app.inject({
          method: 'POST',
          url: h.url,
          headers: { cookie: h.owner.cookie },
          payload: { url: 'http://private.invalid' },
        })
      ).statusCode,
    ).toBe(400);
    expect(h.calls()).toBe(0);
  },
);

it('observes an idle title and reports disabled configuration without external IO', async () => {
  const h = await setup();
  expect((await h.app.inject({ url: h.url, headers: { cookie: h.owner.cookie } })).json()).toEqual({
    state: 'idle',
    candidateCount: 0,
    retryAtMs: null,
  });
  expect(h.calls()).toBe(0);
  const disabled = await setup(false);
  expect((await disabled.post()).json()).toEqual({
    state: 'not_configured',
    candidateCount: 0,
    retryAtMs: null,
  });
  expect(disabled.calls()).toBe(0);
});

it.each([
  [
    'a failing relay',
    (h: Awaited<ReturnType<typeof setup>>) =>
      h.relay.search.mockRejectedValue(new Error('PRIVATE-URL-AND-KEY')),
  ],
  [
    'an unavailable engine',
    (h: Awaited<ReturnType<typeof setup>>) => h.relay.listIndexers.mockResolvedValue(undefined),
  ],
  [
    'a failing metadata lookup',
    (h: Awaited<ReturnType<typeof setup>>) =>
      h.upstream.mockRejectedValue(new Error('PRIVATE-URL-AND-KEY')),
  ],
])('handles %s without leaking diagnostics into logs or replies', async (_name, fail) => {
  const h = await setup();
  fail(h);
  const response = await h.post();
  expect(response.statusCode).toBe(200);
  expect(response.json().state).toBe('inconclusive');
  expect(response.body).not.toContain('PRIVATE');
  expect(h.logs.join('')).not.toContain('PRIVATE');
});

it('backs off a failing relay instead of asking the engine again on the next open', async () => {
  const h = await setup();
  h.relay.listIndexers.mockResolvedValue(undefined);
  await h.post();
  const count = h.calls();
  await h.post();
  expect(h.calls()).toBe(count);
});
