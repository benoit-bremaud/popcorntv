import { describe, expect, it } from 'vitest';
import { planRetrievals, retrievalGoalSatisfied } from './scheduling-policy.js';
import type {
  RetrievalIntent,
  ScheduledProgress,
  SchedulingCandidate,
} from './scheduling-policy.js';

const limits = { linkBytesPerSecond: 1000, bandwidthPercent: 70, maxConcurrent: 3 };
const empty: ScheduledProgress = {
  complete: false,
  startBufferFull: false,
  favouriteThirdFull: false,
  searchComplete: false,
  readySeekOffsets: [],
};
function candidate(
  key: string,
  intent: RetrievalIntent = 'prefetch',
  overrides: Partial<SchedulingCandidate> = {},
): SchedulingCandidate {
  return {
    key,
    targetId: key,
    accountId: key,
    household: true,
    activeLimit: 3,
    intent,
    sequence: 0,
    seekOffset: null,
    retryAtMs: 0,
    ...overrides,
  };
}

describe('retrieval priority and bandwidth policy', () => {
  it('orders playback, early Play, favourite, prefetch and search without dropping queued work', () => {
    const candidates = (['search', 'prefetch', 'favourite', 'early_play', 'playback'] as const).map(
      (intent) => candidate(intent, intent),
    );
    const result = planRetrievals(candidates, new Map(), limits, 0);
    expect(result.selected.map((entry) => entry.intent)).toEqual([
      'playback',
      'early_play',
      'favourite',
    ]);
    expect([...result.queued.keys()]).toEqual(['prefetch', 'search']);
    expect(
      result.selected.reduce((total, entry) => total + entry.downloadLimitBytesPerSecond, 0),
    ).toBe(699);
  });

  it('shares a transfer across profiles while charging each account at most one slot', () => {
    const result = planRetrievals(
      [
        candidate('first', 'prefetch', { targetId: 'shared', accountId: 'a', activeLimit: 1 }),
        candidate('second', 'playback', { targetId: 'shared', accountId: 'a', activeLimit: 1 }),
        candidate('third', 'prefetch', { targetId: 'shared', accountId: 'b' }),
        candidate('other', 'prefetch', { accountId: 'a', activeLimit: 1 }),
      ],
      new Map(),
      limits,
      0,
    );
    expect(result.selected).toHaveLength(1);
    expect(result.selected[0]).toMatchObject({
      targetId: 'shared',
      goal: 'complete',
      downloadLimitBytesPerSecond: 700,
    });
    expect(result.selected[0]?.consumers).toHaveLength(3);
    expect(result.queued.get('other')).toBe('account_quota');
  });

  it('does not borrow a quota-exhausted consumer priority for another account sharing its target', () => {
    const result = planRetrievals(
      [
        candidate('active', 'playback', { accountId: 'a', activeLimit: 1, sequence: 0 }),
        candidate('blocked', 'playback', {
          accountId: 'a',
          activeLimit: 1,
          targetId: 'shared',
          sequence: 1,
        }),
        candidate('eligible', 'prefetch', { accountId: 'b', targetId: 'shared' }),
      ],
      new Map(),
      limits,
      0,
    );
    expect(result.queued.get('blocked')).toBe('account_quota');
    expect(result.selected.find((entry) => entry.targetId === 'shared')?.intent).toBe('prefetch');
  });

  it('places household playback before guest playback and uses stable sequence for equal priorities', () => {
    const result = planRetrievals(
      [
        candidate('guest', 'playback', { household: false, sequence: 0 }),
        candidate('later', 'playback', { sequence: 2 }),
        candidate('earlier', 'playback', { sequence: 1 }),
      ],
      new Map(),
      limits,
      0,
    );
    expect(result.selected.map((entry) => entry.targetId)).toEqual(['earlier', 'later', 'guest']);
  });

  it('never sends zero as a run rate when only one byte per second is available', () => {
    const result = planRetrievals(
      [candidate('a'), candidate('b')],
      new Map(),
      { ...limits, linkBytesPerSecond: 2 },
      0,
    );
    expect(result.selected.map((entry) => entry.downloadLimitBytesPerSecond)).toEqual([1]);
    expect(result.queued.get('b')).toBe('global_quota');
    expect(
      planRetrievals(
        [candidate('a')],
        new Map(),
        { ...limits, linkBytesPerSecond: 0 },
        0,
      ).queued.get('a'),
    ).toBe('bandwidth_unavailable');
  });

  it('keeps failure retries queued until their deadline', () => {
    expect(
      planRetrievals(
        [candidate('a', 'prefetch', { retryAtMs: 100 })],
        new Map(),
        limits,
        99,
      ).queued.get('a'),
    ).toBe('retrying');
    expect(
      planRetrievals([candidate('a', 'prefetch', { retryAtMs: 100 })], new Map(), limits, 100)
        .selected,
    ).toHaveLength(1);
  });

  it('uses the seek window rather than requiring the old start-of-file window', () => {
    const progress = { ...empty, readySeekOffsets: [4096] };
    expect(retrievalGoalSatisfied('early_play', progress, 4096)).toBe(true);
    expect(retrievalGoalSatisfied('early_play', progress, 8192)).toBe(false);
    expect(retrievalGoalSatisfied('playback', progress, 4096)).toBe(false);
    expect(retrievalGoalSatisfied('favourite', { ...empty, favouriteThirdFull: true }, null)).toBe(
      true,
    );
  });

  it.each([-1, 0.1, Number.MAX_SAFE_INTEGER + 1])('rejects invalid link capacity %s', (value) => {
    expect(() =>
      planRetrievals([], new Map(), { ...limits, linkBytesPerSecond: value }, 0),
    ).toThrow(RangeError);
  });

  it('rounds a maximum-safe budget with integer arithmetic and rejects duplicate consumers', () => {
    const result = planRetrievals(
      [candidate('a')],
      new Map(),
      { ...limits, linkBytesPerSecond: Number.MAX_SAFE_INTEGER },
      0,
    );
    expect(result.budgetBytesPerSecond).toBe(
      Number((BigInt(Number.MAX_SAFE_INTEGER) * 70n) / 100n),
    );
    expect(() => planRetrievals([candidate('a'), candidate('a')], new Map(), limits, 0)).toThrow(
      RangeError,
    );
  });
});
