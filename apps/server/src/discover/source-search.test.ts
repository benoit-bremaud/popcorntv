import { mkdtemp, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { afterEach, expect, it, vi } from 'vitest';
import { openDatabase } from '../db/index.js';
import { SourceSearchRepository } from './source-search-repository.js';
import { MovieSourceSearch } from './source-search.js';
import type { MovieSourceReader, SourceCandidate } from './source-search.js';

const candidate: SourceCandidate = {
  reference: 'a'.repeat(40),
  indexerId: 1,
  expectedBytes: 100,
  seeders: 12,
  originalLanguage: 'en',
};
const databases: ReturnType<typeof openDatabase>[] = [];
const dirs: string[] = [];
afterEach(async () => {
  vi.restoreAllMocks();
  for (const db of databases.splice(0)) db.$client.close();
  await Promise.all(dirs.splice(0).map((dir) => rm(dir, { recursive: true, force: true })));
});

it('serves a fresh cached title immediately while another movie is blocked', async () => {
  const h = setup();
  await h.search.search(603);
  h.read.mockImplementation(async () => new Promise(() => undefined));
  const blocked = h.search.search(604);
  await vi.waitFor(() => expect(h.read).toHaveBeenCalledTimes(2));
  expect((await h.search.search(603)).state).toBe('sources_found');
  expect(h.read).toHaveBeenCalledTimes(2);
  await h.search.stop();
  await blocked;
});

it('bounds queue residence without allowing later requests to jump an active serial slot', async () => {
  const h = setup();
  const timers: AbortController[] = [];
  vi.spyOn(AbortSignal, 'timeout').mockImplementation(() => {
    const controller = new AbortController();
    timers.push(controller);
    return controller.signal;
  });
  let finish: ((answer: Awaited<ReturnType<MovieSourceReader>>) => void) | undefined;
  h.read.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const active = h.search.search(603);
  const queued = h.search.search(604);
  await vi.waitFor(() => expect(h.read).toHaveBeenCalledTimes(1));
  timers[1]?.abort(new DOMException('deadline', 'TimeoutError'));
  expect((await queued).state).toBe('busy');
  const next = h.search.search(605);
  await Promise.resolve();
  expect(h.read).toHaveBeenCalledTimes(1);
  finish?.({ state: 'inconclusive', candidates: [] });
  await active;
  await vi.waitFor(() => expect(h.read).toHaveBeenCalledTimes(2));
  await h.search.stop();
  await next;
});
function setup(path = ':memory:') {
  const db = openDatabase(path);
  databases.push(db);
  let now = 1_000_000;
  const repository = new SourceSearchRepository(db, () => now);
  const read = vi.fn<MovieSourceReader>(async () => ({
    state: 'sources_found',
    candidates: [candidate],
  }));
  const search = new MovieSourceSearch(repository, read, () => now);
  return {
    db,
    repository,
    read,
    search,
    advance: (ms: number) => {
      now += ms;
    },
  };
}

it('coalesces two opens, reuses the persisted result and keeps candidate references private', async () => {
  const h = setup();
  const first = h.search.search(603);
  const second = h.search.search(603);
  expect(first).toBe(second);
  expect(await first).toEqual({ state: 'sources_found', candidateCount: 1, retryAtMs: 1_300_000 });
  expect(await h.search.search(603)).toEqual(await first);
  expect(h.read).toHaveBeenCalledTimes(1);
  expect(h.repository.candidates(603)).toEqual([candidate]);
  expect(JSON.stringify(h.search.observe(603))).not.toContain(candidate.reference);
  h.advance(300_000);
  expect(h.search.observe(603).state).toBe('idle');
  expect(h.repository.candidates(603)).toEqual([]);
  await h.search.search(603);
  expect(h.read).toHaveBeenCalledTimes(2);
});

it('serializes different movies and refuses excess pending work without source IO', async () => {
  const h = setup();
  let release: (() => void) | undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  h.read.mockImplementation(async () => {
    await gate;
    return { state: 'inconclusive', candidates: [] };
  });
  const active = Array.from({ length: 32 }, (_, i) => h.search.search(i + 1));
  await vi.waitFor(() => expect(h.read).toHaveBeenCalledTimes(1));
  expect(await h.search.search(99)).toMatchObject({ state: 'busy', retryAtMs: 1_001_000 });
  release?.();
  await Promise.all(active);
  expect(h.read).toHaveBeenCalledTimes(32);
});

it('contains private reader failures and does not poison subsequent movie searches', async () => {
  const h = setup();
  h.read.mockRejectedValueOnce(new Error('PRIVATE-key-and-title'));
  expect(await h.search.search(603)).toEqual({
    state: 'inconclusive',
    candidateCount: 0,
    retryAtMs: 1_060_000,
  });
  expect((await h.search.search(604)).state).toBe('sources_found');
});

it('aborts active IO and drains queued requests on shutdown without starting more IO', async () => {
  const h = setup();
  h.read.mockImplementation(
    async (_id, signal) =>
      new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new Error('PRIVATE')), { once: true });
      }),
  );
  const active = h.search.search(603);
  const queued = h.search.search(604);
  await vi.waitFor(() => expect(h.read).toHaveBeenCalledTimes(1));
  await h.search.stop();
  expect((await active).state).toBe('stopped');
  expect((await queued).state).toBe('stopped');
  expect((await h.search.search(605)).state).toBe('stopped');
  expect(h.read).toHaveBeenCalledTimes(1);
});

it('stops promptly even if a dependency has not settled, and ignores its late answer', async () => {
  const h = setup();
  let finish: ((answer: Awaited<ReturnType<MovieSourceReader>>) => void) | undefined;
  h.read.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const operation = h.search.search(603);
  await vi.waitFor(() => expect(h.read).toHaveBeenCalledTimes(1));
  await h.search.stop();
  expect((await operation).state).toBe('stopped');
  finish?.({ state: 'sources_found', candidates: [candidate] });
  await Promise.resolve();
  expect(h.repository.candidates(603)).toEqual([]);
});

it('fences a crashed lease across SQLite connections and ignores old completions', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'pctv-source-fencing-'));
  dirs.push(dir);
  const path = join(dir, 'db.sqlite');
  const h = setup(path);
  const other = setup(path);
  const first = h.repository.claim(603);
  expect(typeof first).toBe('string');
  expect(other.repository.claim(603)).toMatchObject({ state: 'searching' });
  h.advance(120_000);
  other.advance(120_000);
  const second = other.repository.claim(603);
  expect(typeof second).toBe('string');
  expect(first).not.toBe(second);
  h.repository.finish(603, String(first), 'sources_found', [candidate]);
  expect(h.repository.observe(603).state).toBe('searching');
  expect(other.repository.finish(603, String(second), 'inconclusive', [])).toMatchObject({
    state: 'inconclusive',
    candidateCount: 0,
  });
  h.repository.finish(603, String(second), 'sources_found', [candidate]);
  expect(h.repository.candidates(603)).toEqual([]);
});

it('does not publish an expired lease even before another claimant starts', () => {
  const h = setup();
  const token = h.repository.claim(603);
  h.advance(120_000);
  expect(h.repository.finish(603, String(token), 'sources_found', [candidate]).state).toBe('idle');
});

it('retains movie results and independent indexer backoff on database reopen, without startup IO', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'pctv-source-'));
  dirs.push(dir);
  const path = join(dir, 'db.sqlite');
  const h = setup(path);
  await h.search.search(603);
  h.repository.defer(1, 120_000);
  h.repository.defer(2, 60_000);
  h.db.$client.close();
  databases.splice(databases.indexOf(h.db), 1);
  const resumed = setup(path);
  expect(resumed.search.observe(603).state).toBe('sources_found');
  expect(resumed.read).not.toHaveBeenCalled();
  expect(resumed.repository.deferred(1)).toBe(true);
  resumed.advance(60_000);
  expect(resumed.repository.deferred(1)).toBe(true);
  expect(resumed.repository.deferred(2)).toBe(false);
  await resumed.search.search(603);
  expect(resumed.read).not.toHaveBeenCalled();
});

it('bounds delays, preserves the longer backoff and prunes old title evidence on explicit search', () => {
  const h = setup();
  h.repository.defer(1, 300_000);
  h.repository.defer(1, 60_000);
  h.advance(60_000);
  expect(h.repository.deferred(1)).toBe(true);
  h.repository.claim(603);
  h.advance(86_400_000);
  h.repository.claim(604);
  expect(h.db.$client.prepare('SELECT COUNT(*) AS n FROM movie_source_searches').get()).toEqual({
    n: 1,
  });
  expect(h.repository.observe(603).state).toBe('idle');
});

it.each([0, -1, 1.5, NaN, Infinity, 2_147_483_648])(
  'refuses invalid movie identity %s before external IO',
  async (id) => {
    const h = setup();
    await expect(h.search.search(id)).rejects.toThrow(/^invalid source search identity$/);
    expect(h.read).not.toHaveBeenCalled();
  },
);
it.each([NaN, Infinity])('refuses non-finite indexer delays %s', (delay) => {
  const h = setup();
  expect(() => h.repository.defer(1, delay)).toThrow(/^invalid source indexer backoff$/);
});
