import { describe, expect, it } from 'vitest';
import {
  cacheCeiling,
  decideCacheReservation,
  DEFAULT_CACHE_LIMIT_BYTES,
  MIN_FREE_RESERVE_BYTES,
} from './cache-policy.js';
import type { CacheEntry, CacheReservation, CacheSpace } from './cache-policy.js';

// Quantities in GiB keep the 15% share above the 2 GiB floor unless a test says otherwise.
const G = 1024 ** 3;
const space: CacheSpace = { volumeBytes: 1000 * G, availableBytes: 500 * G, cacheBytes: 400 * G };
const now = 1_000_000;
const request: CacheReservation = { entryId: 'new', bytes: 400 * G, kind: 'prefetch', priority: 1 };
const entry = (id: string, values: Partial<CacheEntry> = {}): CacheEntry => ({
  id,
  bytes: 10 * G,
  lastOpenedAt: 0,
  lastPlayedAt: null,
  activeReaders: 0,
  favouriteBytes: 0,
  priority: 1,
  ...values,
});
const decide = (entries: readonly CacheEntry[], overrides: Partial<CacheReservation> = {}) =>
  decideCacheReservation(space, 400 * G, entries, { ...request, ...overrides }, now, 1000 * G);

describe('cache ceiling', () => {
  it('adds existing allocation back to free space and honours the owner ceiling', () => {
    expect(
      cacheCeiling({ volumeBytes: 100 * G, cacheBytes: 40 * G, availableBytes: 60 * G }, 100 * G),
    ).toBe(85 * G);
    expect(cacheCeiling(space, 600 * G)).toBe(600 * G);
    expect(cacheCeiling(space, 0)).toBe(0);
    expect(DEFAULT_CACHE_LIMIT_BYTES).toBe(100 * 1024 ** 3);
    expect(cacheCeiling({ volumeBytes: 2 ** 50, availableBytes: 2 ** 49, cacheBytes: 0 })).toBe(
      DEFAULT_CACHE_LIMIT_BYTES,
    );
  });

  it('rounds the 15% share upward and clamps pressure to zero', () => {
    const volumeBytes = 100 * G + 1;
    expect(
      cacheCeiling({ volumeBytes, availableBytes: volumeBytes, cacheBytes: 0 }, volumeBytes),
    ).toBe(85 * G);
    expect(cacheCeiling({ volumeBytes: 100 * G, availableBytes: 10 * G, cacheBytes: 0 })).toBe(0);
  });

  it('keeps 2 GiB free when 15% of a small volume is less', () => {
    expect(MIN_FREE_RESERVE_BYTES).toBe(2 * G);
    const small = (volumeBytes: number) =>
      cacheCeiling({ volumeBytes, availableBytes: volumeBytes, cacheBytes: 0 }, volumeBytes);
    expect(small(10 * G)).toBe(8 * G);
    expect(small(13 * G)).toBe(11 * G);
    expect(small(14 * G)).toBe(Number(14n * BigInt(G) - (14n * BigInt(G) * 15n + 99n) / 100n));
    expect(small(2 * G)).toBe(0);
    expect(small(G)).toBe(0);
  });

  it('keeps exact arithmetic at the largest supported integer', () => {
    const volumeBytes = Number.MAX_SAFE_INTEGER;
    const expected = Number(BigInt(volumeBytes) - (BigInt(volumeBytes) * 15n + 99n) / 100n);
    expect(
      cacheCeiling({ volumeBytes, availableBytes: volumeBytes, cacheBytes: 0 }, volumeBytes),
    ).toBe(expected);
  });

  it.each([-1, 0.1, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1])(
    'refuses invalid quantities: %s',
    (value) => {
      for (const key of ['volumeBytes', 'availableBytes', 'cacheBytes'] as const)
        expect(() => cacheCeiling({ ...space, [key]: value })).toThrow(RangeError);
      expect(() => cacheCeiling(space, value)).toThrow(RangeError);
    },
  );

  it('refuses absent or inconsistent volume accounting', () => {
    expect(() => cacheCeiling({ volumeBytes: 0, availableBytes: 0, cacheBytes: 0 })).toThrow(
      RangeError,
    );
    expect(() => cacheCeiling({ ...space, availableBytes: 601 * G })).toThrow(RangeError);
  });
});

describe('cache pressure actions', () => {
  it('accepts an exact-boundary reservation and counts outstanding promises', () => {
    expect(decide([], { bytes: 350 * G })).toEqual({ state: 'reserve', ceilingBytes: 750 * G });
    expect(
      decideCacheReservation(space, 750 * G, [], { ...request, bytes: 1 }, now, 1000 * G),
    ).toEqual({
      state: 'pressure',
      action: 'refuse_preparation',
    });
    expect(
      decideCacheReservation(space, Number.MAX_SAFE_INTEGER, [], request, now, 1000 * G).state,
    ).toBe('pressure');
  });

  it('evicts the oldest unplayed prefetch before any played entry, without mutating input', () => {
    const entries = Object.freeze([
      Object.freeze(entry('played', { lastPlayedAt: 1 })),
      Object.freeze(entry('recent', { lastOpenedAt: 100 })),
      Object.freeze(entry('oldest', { lastOpenedAt: 50 })),
    ]);
    expect(decide(entries)).toEqual({
      state: 'evict',
      entryId: 'oldest',
      reason: 'unplayed_prefetch',
    });
    expect(entries.map((row) => row.id)).toEqual(['played', 'recent', 'oldest']);
  });

  it('then chooses the oldest last playback, with a deterministic identity tie break', () => {
    expect(
      decide([
        entry('later', { lastPlayedAt: 20 }),
        entry('b', { lastPlayedAt: 10 }),
        entry('a', { lastPlayedAt: 10 }),
      ]),
    ).toEqual({ state: 'evict', entryId: 'a', reason: 'idle_playback' });
  });

  it('never deletes active readers, favourite-bearing entries or the requested entry', () => {
    const entries = [
      entry('active', { activeReaders: 2 }),
      entry('favourite', { favouriteBytes: G }),
      entry('new'),
    ];
    expect(decide(entries)).toEqual({ state: 'pressure', action: 'refuse_preparation' });
    expect(decide(entries, { kind: 'playback' })).toEqual({
      state: 'pressure',
      action: 'release_played_or_pause',
    });
    expect(decide(entries, { kind: 'favourite' })).toEqual({
      state: 'pressure',
      action: 'refuse_preparation',
    });
  });

  it('reads a stamp after now as just opened when the clock stepped back', () => {
    expect(decide([entry('ahead', { lastOpenedAt: now + 1 })])).toEqual({
      state: 'pressure',
      action: 'refuse_preparation',
    });
    expect(
      decide([entry('ahead', { lastPlayedAt: now + 1 }), entry('older', { lastPlayedAt: now })]),
    ).toEqual({ state: 'evict', entryId: 'older', reason: 'idle_playback' });
  });

  it('refuses growth whose whole reservation cannot fit, before proposing any eviction', () => {
    const entries = [entry('old', { lastOpenedAt: 50 })];
    expect(decide(entries, { bytes: 351 * G, totalBytes: 751 * G })).toEqual({
      state: 'pressure',
      action: 'refuse_preparation',
    });
    expect(decide(entries, { bytes: 400 * G, totalBytes: 750 * G })).toEqual({
      state: 'evict',
      entryId: 'old',
      reason: 'unplayed_prefetch',
    });
    expect(() => decide(entries, { totalBytes: -1 })).toThrow(RangeError);
  });

  it('ignores empty entries that cannot free allocation', () => {
    expect(decide([entry('empty', { bytes: 0 })]).state).toBe('pressure');
  });

  it.each([1, 2])('protects a recent sheet against prefetch priority %s or lower', (priority) => {
    expect(decide([entry('recent', { lastOpenedAt: now - 299_999, priority })]).state).toBe(
      'pressure',
    );
  });

  it('expires recent-sheet protection at five minutes and lets more urgent work proceed', () => {
    expect(decide([entry('boundary', { lastOpenedAt: now - 300_000 })]).state).toBe('evict');
    const recent = entry('recent', { lastOpenedAt: now });
    expect(decide([recent], { priority: 2 }).state).toBe('evict');
    expect(decide([recent], { kind: 'playback' }).state).toBe('evict');
    expect(decide([recent], { kind: 'favourite' }).state).toBe('evict');
  });

  it('does not purge unrelated titles for a request that cannot fit alone', () => {
    expect(decide([entry('owned')], { bytes: 751 * G }).state).toBe('pressure');
    expect(decideCacheReservation(space, 400 * G, [entry('owned')], request, now, 0).state).toBe(
      'pressure',
    );
  });

  it('recomputes the ceiling after a pressure action or external volume consumption', () => {
    const candidate = entry('oldest', { bytes: 100 * G });
    expect(decide([candidate], { bytes: 351 * G }).state).toBe('evict');
    // Physical deletion moves cache bytes to available bytes. The ceiling stays 750.
    const freed = { ...space, cacheBytes: 300 * G, availableBytes: 600 * G };
    expect(
      decideCacheReservation(freed, 300 * G, [], { ...request, bytes: 351 * G }, now, 1000 * G),
    ).toEqual({
      state: 'reserve',
      ceilingBytes: 750 * G,
    });
    expect(
      decideCacheReservation(
        { ...freed, availableBytes: 200 * G },
        300 * G,
        [],
        request,
        now,
        1000 * G,
      ).state,
    ).toBe('pressure');
  });

  it('refuses corrupt metadata and accounting before any decision', () => {
    for (const bad of [
      entry('x', { activeReaders: -1 }),
      entry('x', { favouriteBytes: 11 * G }),
      entry('x', { priority: NaN }),
      entry(''),
    ])
      expect(() => decide([bad])).toThrow(RangeError);
    expect(() => decide([entry('same'), entry('same')])).toThrow(RangeError);
    expect(() => decide([], { bytes: -1 })).toThrow(RangeError);
    expect(() => decide([], { entryId: '' })).toThrow(RangeError);
    expect(() => decideCacheReservation(space, 399 * G, [], request, now, 1000 * G)).toThrow(
      RangeError,
    );
    expect(() => decideCacheReservation(space, 400 * G, [], request, -1, 1000 * G)).toThrow(
      RangeError,
    );
  });
});
