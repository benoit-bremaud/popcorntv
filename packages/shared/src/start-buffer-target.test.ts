import { describe, expect, it } from 'vitest';
import { DEFAULT_START_BUFFER_SETTINGS, startBufferTarget } from './index.js';
import type { StartBufferObservation, StartBufferSettings } from './index.js';

// 1,000 bytes/s = 8,000 bits/s; the 1.25 margin requires 10,000 bits/s.
const media: StartBufferObservation = {
  fileSizeBytes: 1_000_000,
  durationSec: 1000,
  startSec: 0,
  measuredBitsPerSec: 10_000,
  verifiedContiguousBytes: 0,
};
const settings = DEFAULT_START_BUFFER_SETTINGS;

describe('startBufferTarget', () => {
  it('fills from contiguous verified bytes at sustained fast speed', () => {
    const trace = [0, 15_000, 29_999, 30_000, 40_000];

    const results = trace.map((verifiedContiguousBytes) =>
      startBufferTarget({ ...media, verifiedContiguousBytes }),
    );

    expect(results.map((r) => r.targetBytes)).toEqual([30_000, 30_000, 30_000, 30_000, 30_000]);
    expect(results.map((r) => r.fillRatio)).toEqual([0, 0.5, 29_999 / 30_000, 1, 1]);
    expect(results.map((r) => r.full)).toEqual([false, false, false, true, true]);
    expect(results.every((r) => !r.playbackMayPause)).toBe(true);
  });

  it.each([
    [null, 30_000, false],
    [20_000, 30_000, false],
    [10_000, 30_000, false],
    [9_500, 80_000, false],
    [8_000, 100_000, true],
    [0, 100_000, true],
  ] as const)('sizes measured speed %s with the margin and both caps', (speed, target, warning) => {
    const result = startBufferTarget({ ...media, measuredBitsPerSec: speed });

    expect(result.targetBytes).toBeCloseTo(target, 8);
    expect(result.playbackMayPause).toBe(warning);
  });

  it('reaches the cap on a slow source and announces the pause risk', () => {
    const results = [99_999, 100_000, 100_001].map((verifiedContiguousBytes) =>
      startBufferTarget({ ...media, measuredBitsPerSec: 1000, verifiedContiguousBytes }),
    );

    expect(results.map((r) => r.full)).toEqual([false, true, true]);
    expect(results.map((r) => r.fillRatio)).toEqual([0.99999, 1, 1]);
    expect(results.every((r) => r.targetBytes === 100_000 && r.playbackMayPause)).toBe(true);
  });

  it('reaches an integral uncapped target without a floating-point phantom byte', () => {
    const result = startBufferTarget({
      ...media,
      measuredBitsPerSec: 9500,
      verifiedContiguousBytes: 80_000,
    });

    expect(result).toEqual({
      targetBytes: 80_000,
      full: true,
      fillRatio: 1,
      playbackMayPause: false,
    });
  });

  it('normalizes integer needs after non-integral bitrate arithmetic', () => {
    const input = {
      ...media,
      fileSizeBytes: 1_000_000_000,
      durationSec: 600,
      measuredBitsPerSec: 16_000_000,
      verifiedContiguousBytes: 90_000_000,
    };

    expect(startBufferTarget(input)).toEqual({
      targetBytes: 90_000_000,
      full: true,
      fillRatio: 1,
      playbackMayPause: false,
    });
    expect(startBufferTarget({ ...input, verifiedContiguousBytes: 89_999_999 }).full).toBe(false);
    expect(startBufferTarget(input, { ...settings, maxBytes: 90_000_000 }).playbackMayPause).toBe(
      false,
    );
  });

  it('keeps a real fractional need above integral verified coverage', () => {
    const result = startBufferTarget(
      { ...media, verifiedContiguousBytes: 30_000 },
      { ...settings, floorSec: 30.00025 },
    );

    expect(result.targetBytes).toBeCloseTo(30_000.25, 8);
    expect(result.full).toBe(false);
    expect(result.fillRatio).toBeLessThan(1);
  });

  it('normalizes an integral relative cap before comparing the need for a warning', () => {
    const result = startBufferTarget(
      { ...media, fileSizeBytes: 100, measuredBitsPerSec: null, verifiedContiguousBytes: 29 },
      { ...settings, floorSec: 290, maxFileRatio: 0.29 },
    );

    expect(result).toEqual({ targetBytes: 29, full: true, fillRatio: 1, playbackMayPause: false });
  });

  it('preserves quarter-byte caps even when relative floating-point error bounds grow large', () => {
    const fileSizeBytes = 2 ** 51;
    const maxFileRatio = 0.5000000000000001;
    const result = startBufferTarget(
      {
        ...media,
        fileSizeBytes,
        durationSec: 1,
        measuredBitsPerSec: null,
        verifiedContiguousBytes: fileSizeBytes / 2,
      },
      { ...settings, maxBytes: Number.MAX_SAFE_INTEGER, maxFileRatio },
    );

    expect(result.targetBytes).toBe(fileSizeBytes * maxFileRatio);
    expect(result.full).toBe(false);
    expect(result.fillRatio).toBeLessThan(1);
  });

  it('recomputes unknown, oscillating, collapsed and recovered speed without a full-file latch', () => {
    const results = [null, 20_000, 0, 9_500, 20_000, null].map((measuredBitsPerSec) =>
      startBufferTarget({ ...media, measuredBitsPerSec, verifiedContiguousBytes: 30_000 }),
    );

    expect(results.map((r) => r.full)).toEqual([true, true, false, false, true, true]);
    expect(results.map((r) => r.playbackMayPause)).toEqual([
      false,
      false,
      true,
      false,
      false,
      false,
    ]);
    const targets = [30_000, 30_000, 100_000, 80_000, 30_000, 30_000];
    targets.forEach((target, index) => expect(results[index]?.targetBytes).toBeCloseTo(target, 8));
  });

  it('uses the remaining duration from a resumed position', () => {
    const result = startBufferTarget({ ...media, startSec: 900, measuredBitsPerSec: 5000 });

    expect(result).toEqual({
      targetBytes: 80_000,
      full: false,
      fillRatio: 0,
      playbackMayPause: false,
    });
  });

  it('bounds the floor by the remaining media at EOF', () => {
    const result = startBufferTarget({
      ...media,
      startSec: 990,
      measuredBitsPerSec: 0,
      verifiedContiguousBytes: 10_000,
    });

    expect(result).toEqual({
      targetBytes: 10_000,
      full: true,
      fillRatio: 1,
      playbackMayPause: false,
    });
  });

  it('returns a complete empty remainder at the exact end', () => {
    const result = startBufferTarget({ ...media, startSec: 1000 });

    expect(result).toEqual({ targetBytes: 0, full: true, fillRatio: 1, playbackMayPause: false });
  });

  it('allows a short complete file and lets the cap take precedence over the floor', () => {
    const result = startBufferTarget({
      ...media,
      fileSizeBytes: 10_000,
      durationSec: 10,
      verifiedContiguousBytes: 10_000,
    });

    expect(result).toEqual({ targetBytes: 1000, full: true, fillRatio: 1, playbackMayPause: true });
  });

  it('keeps sub-byte targets positive and requires whole verified bytes to reach them', () => {
    const input = { ...media, fileSizeBytes: 1, durationSec: 100 };

    expect(startBufferTarget(input)).toEqual({
      targetBytes: 0.1,
      full: false,
      fillRatio: 0,
      playbackMayPause: true,
    });
    expect(startBufferTarget({ ...input, verifiedContiguousBytes: 1 }).full).toBe(true);
  });

  it('selects the absolute GiB cap for large files', () => {
    const result = startBufferTarget({
      ...media,
      fileSizeBytes: 20 * 1024 ** 3,
      measuredBitsPerSec: 0,
    });

    expect(result.targetBytes).toBe(1024 ** 3);
    expect(result.playbackMayPause).toBe(true);
  });

  it('does not warn when the need equals the cap, and warns immediately above it', () => {
    const input = { ...media, measuredBitsPerSec: null };

    expect(startBufferTarget(input, { ...settings, maxBytes: 30_000 }).playbackMayPause).toBe(
      false,
    );
    expect(startBufferTarget(input, { ...settings, maxBytes: 29_999 }).playbackMayPause).toBe(true);
  });

  it('accepts independently configured floor, margin and caps', () => {
    const input = { ...media, measuredBitsPerSec: 8000 };

    expect(startBufferTarget(input, { ...settings, floorSec: 60, margin: 1 }).targetBytes).toBe(
      60_000,
    );
    expect(startBufferTarget(input, { ...settings, maxBytes: 40_000 }).targetBytes).toBe(40_000);
    expect(startBufferTarget(input, { ...settings, maxFileRatio: 0.05 }).targetBytes).toBe(50_000);
    expect(startBufferTarget(input, { ...settings, maxFileRatio: 1 }).targetBytes).toBeCloseTo(
      230_000,
    );
  });

  it('uses average bitrate for VBR estimates and never counts unverified or disjoint bytes', () => {
    // Same duration but twice the size means twice the average consumption. The
    // caller reports only 10 kB contiguous coverage, even if other pieces exist.
    const trace = [1_000_000, 2_000_000].map((fileSizeBytes) =>
      startBufferTarget({ ...media, fileSizeBytes, verifiedContiguousBytes: 10_000 }),
    );

    expect(trace[0]).toEqual({
      targetBytes: 30_000,
      full: false,
      fillRatio: 1 / 3,
      playbackMayPause: false,
    });
    expect(trace[1]).toEqual({
      targetBytes: 200_000,
      full: false,
      fillRatio: 0.05,
      playbackMayPause: true,
    });
  });

  it.each<Partial<StartBufferObservation>>([
    ...[0, -1, 0.5, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1].map((fileSizeBytes) => ({
      fileSizeBytes,
    })),
    ...[0, -1, NaN, Infinity].map((durationSec) => ({ durationSec })),
    ...[-1, 1001, NaN, Infinity].map((startSec) => ({ startSec })),
    ...[-1, NaN, Infinity].map((measuredBitsPerSec) => ({ measuredBitsPerSec })),
    ...[-1, 0.5, NaN, Infinity, 1_000_001].map((verifiedContiguousBytes) => ({
      verifiedContiguousBytes,
    })),
  ])('rejects invalid observations rather than returning a full button: %j', (patch) => {
    expect(() => startBufferTarget({ ...media, ...patch })).toThrow(RangeError);
  });

  it.each<Partial<StartBufferSettings>>([
    ...[0, -1, NaN, Infinity].map((floorSec) => ({ floorSec })),
    ...[0, 0.99, NaN, Infinity].map((margin) => ({ margin })),
    ...[0, -1, 0.5, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1].map((maxBytes) => ({ maxBytes })),
    ...[0, -1, 1.01, NaN, Infinity].map((maxFileRatio) => ({ maxFileRatio })),
  ])('rejects invalid configuration: %j', (patch) => {
    expect(() => startBufferTarget(media, { ...settings, ...patch })).toThrow(RangeError);
  });

  it('rejects arithmetic that overflows or underflows the target', () => {
    expect(() => startBufferTarget({ ...media, durationSec: Number.MIN_VALUE })).toThrow(
      RangeError,
    );
    expect(() => startBufferTarget(media, { ...settings, margin: Number.MAX_VALUE })).toThrow(
      RangeError,
    );
    expect(() =>
      startBufferTarget(
        { ...media, fileSizeBytes: 1, durationSec: 1 },
        { ...settings, maxFileRatio: Number.MIN_VALUE, floorSec: Number.MIN_VALUE },
      ),
    ).not.toThrow();
    expect(() =>
      startBufferTarget(
        { ...media, fileSizeBytes: 1, durationSec: Number.MAX_VALUE },
        { ...settings, floorSec: Number.MIN_VALUE },
      ),
    ).toThrow(RangeError);
  });

  it('does not mutate observations or settings', () => {
    const input = Object.freeze({ ...media });
    const config = Object.freeze({ ...settings });

    startBufferTarget(input, config);

    expect(input).toEqual(media);
    expect(config).toEqual(settings);
    expect(Object.isFrozen(DEFAULT_START_BUFFER_SETTINGS)).toBe(true);
  });
});
