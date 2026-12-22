import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  RetrievalScheduler,
  DEFAULT_SCHEDULER_SETTINGS,
  startRetrievalScheduler,
} from './scheduler.js';
import type {
  RetrievalAccountPolicy,
  SchedulerControl,
  SchedulerEngine,
  SchedulerObservation,
  SchedulerPrincipal,
} from './scheduler.js';

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function pausedTransfer(targetId: string): SchedulerObservation {
  return {
    targetId,
    running: false,
    downloadLimitBytesPerSecond: 0,
    complete: false,
    startBufferFull: false,
    favouriteThirdFull: false,
    searchComplete: false,
    readySeekOffsets: [],
    failure: null,
  };
}

function fixture(maxConcurrent = 3) {
  let time = 1_000_000;
  const jobs = new Map<string, SchedulerObservation>();
  const policies = new Map<string, RetrievalAccountPolicy>();
  const profiles = new Map<string, string>();
  const trace: SchedulerControl[][] = [];
  const inspect = vi.fn<SchedulerEngine['inspect']>(async () => ({
    complete: true,
    jobs: [...jobs.values()],
  }));
  const apply = vi.fn<SchedulerEngine['apply']>(async (controls) => {
    trace.push([...controls]);
    return controls.map((control) => {
      expect(Object.isFrozen(control)).toBe(true);
      expect(Object.isFrozen(control.seekOffsets)).toBe(true);
      const previous = jobs.get(control.targetId);
      const running = control.running && (previous?.failure ?? null) === null;
      const observation: SchedulerObservation = {
        targetId: control.targetId,
        running,
        downloadLimitBytesPerSecond: running ? control.downloadLimitBytesPerSecond : 0,
        complete: previous?.complete ?? false,
        startBufferFull: previous?.startBufferFull ?? false,
        favouriteThirdFull: previous?.favouriteThirdFull ?? false,
        searchComplete: previous?.searchComplete ?? false,
        readySeekOffsets: previous?.readySeekOffsets ?? [],
        failure: previous?.failure ?? null,
      };
      jobs.set(control.targetId, observation);
      return { token: control.token, observation };
    });
  });
  const logger = { warn: vi.fn() };
  const scheduler = new RetrievalScheduler(
    { inspect, apply },
    (principal) =>
      profiles.get(principal.profileId) === principal.accountId
        ? policies.get(principal.accountId)
        : undefined,
    logger,
    { ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 1000, maxConcurrent },
    () => time,
    100,
  );
  const principal = (
    accountId: string,
    profileId = `profile_${accountId}`,
    group: 'household' | 'guest' = 'household',
  ): SchedulerPrincipal => {
    profiles.set(profileId, accountId);
    if (!policies.has(accountId)) policies.set(accountId, { adult: true, group });
    return { accountId, profileId };
  };
  return {
    scheduler,
    jobs,
    policies,
    trace,
    inspect,
    apply,
    logger,
    principal,
    advance: (amount: number) => {
      time += amount;
    },
  };
}

describe('retrieval scheduling control', () => {
  it('starts on sheet open, refreshes the same job and never demotes active playback on another open', async () => {
    const h = fixture();
    const actor = h.principal('a');
    expect((await h.scheduler.request(actor, 'sheet', 'movie')).state).toBe('retrieving');
    await h.scheduler.request(actor, 'sheet', 'movie', 'playback');
    h.advance(1000);
    h.trace.length = 0;
    await h.scheduler.request(actor, 'sheet', 'movie');
    expect(h.jobs.size).toBe(1);
    expect(
      h.trace.flat().every((command) => command.running && command.intent === 'playback'),
    ).toBe(true);
    expect(h.trace.flat()[0]?.lastSheetOpenedAt).toBe(1_001_000);
  });

  it('confirms reductions before additional grants and keeps the total bounded', async () => {
    const h = fixture();
    const a = h.principal('a');
    await h.scheduler.request(a, 'a', 'one');
    h.trace.length = 0;
    await h.scheduler.request(a, 'b', 'two');
    expect(h.trace[0]?.map((entry) => [entry.targetId, entry.downloadLimitBytesPerSecond])).toEqual(
      [['one', 350]],
    );
    expect(h.trace[1]?.map((entry) => entry.targetId)).toEqual(['two']);
    expect(
      [...h.jobs.values()].reduce(
        (sum, job) => sum + (job.running ? job.downloadLimitBytesPerSecond : 0),
        0,
      ),
    ).toBe(700);
  });

  it('preempts the lowest-priority prefetch before starting playback', async () => {
    const h = fixture();
    for (const id of ['one', 'two', 'three']) await h.scheduler.request(h.principal(id), id, id);
    h.trace.length = 0;
    await h.scheduler.request(h.principal('viewer'), 'play', 'four', 'playback');
    expect(h.trace[0]?.map((entry) => [entry.targetId, entry.running])).toEqual([['three', false]]);
    expect(h.trace.at(-1)?.some((entry) => entry.targetId === 'four' && entry.running)).toBe(true);
    expect(h.scheduler.observe(h.principal('three'), 'three')).toMatchObject({
      state: 'queued',
      reason: 'global_quota',
    });
  });

  it('enforces per-account defaults while several profiles share a single target slot', async () => {
    const h = fixture(8);
    const a = h.principal('a');
    await h.scheduler.request(a, 'one', 'one');
    await h.scheduler.request(h.principal('a', 'second_profile'), 'shared', 'one');
    await h.scheduler.request(a, 'two', 'two');
    await h.scheduler.request(a, 'three', 'three');
    expect(await h.scheduler.request(a, 'four', 'four')).toMatchObject({
      state: 'queued',
      reason: 'account_quota',
    });
    const guest = h.principal('b', 'guest_profile', 'guest');
    await h.scheduler.request(guest, 'one', 'guest_one');
    await h.scheduler.request(guest, 'two', 'guest_two');
    expect(await h.scheduler.request(guest, 'three', 'guest_three')).toMatchObject({
      state: 'queued',
      reason: 'account_quota',
    });
    expect([...h.jobs.values()].filter((job) => job.running)).toHaveLength(5);
  });

  it('requires explicit adult authorization and profile ownership before any engine call', async () => {
    const h = fixture();
    const actor = h.principal('a');
    h.policies.set('a', { adult: false, group: 'household' });
    expect((await h.scheduler.request(actor, 'one', 'one')).state).toBe('not_allowed');
    expect(
      (await h.scheduler.request({ accountId: 'other', profileId: actor.profileId }, 'one', 'one'))
        .state,
    ).toBe('not_allowed');
    expect(h.inspect).not.toHaveBeenCalled();
    expect(h.apply).not.toHaveBeenCalled();
  });

  it('stops only after the last playback consumer closes, preserving the cached target', async () => {
    const h = fixture();
    const a = h.principal('a');
    const b = h.principal('b');
    await h.scheduler.request(a, 'play', 'shared', 'playback');
    await h.scheduler.request(b, 'play', 'shared', 'playback');
    await h.scheduler.close(a, 'play');
    expect(h.jobs.get('shared')?.running).toBe(true);
    await h.scheduler.close(b, 'play');
    expect(h.jobs.get('shared')?.running).toBe(false);
    expect(h.jobs.has('shared')).toBe(true);
    expect(h.scheduler.observe(a, 'play')).toBeUndefined();
  });

  it('prioritizes missing seek windows and does not expose a foreign consumer', async () => {
    const h = fixture();
    const a = h.principal('a');
    const b = h.principal('b');
    await h.scheduler.request(a, 'play', 'movie', 'playback');
    await h.scheduler.seek(a, 'play', 8192);
    expect(h.trace.flat().at(-1)?.seekOffsets).toEqual([8192]);
    expect(h.scheduler.observe(b, 'play')).toBeUndefined();
    expect((await h.scheduler.seek(b, 'play', 0)).state).toBe('not_allowed');
  });

  it('backs off on source/VPN failures and resumes when the verified engine reports recovery', async () => {
    const h = fixture();
    const actor = h.principal('a');
    await h.scheduler.request(actor, 'play', 'movie', 'playback');
    const original = h.jobs.get('movie');
    if (!original) throw new Error('Expected running target');
    h.jobs.set('movie', {
      ...original,
      failure: 'vpn',
      running: false,
      downloadLimitBytesPerSecond: 0,
    });
    await h.scheduler.tick();
    expect(h.scheduler.observe(actor, 'play')).toMatchObject({
      state: 'vpn_unavailable',
      retryAtMs: 1_001_000,
    });
    const calls = h.apply.mock.calls.length;
    h.advance(500);
    await h.scheduler.tick();
    expect(h.apply).toHaveBeenCalledTimes(calls);
    h.jobs.set('movie', {
      ...original,
      failure: null,
      running: false,
      downloadLimitBytesPerSecond: 0,
    });
    await h.scheduler.tick();
    expect(h.jobs.get('movie')?.running).toBe(true);
  });

  it('does not discard a verified start buffer when the source becomes unavailable', async () => {
    const h = fixture();
    const actor = h.principal('a');
    await h.scheduler.request(actor, 'sheet', 'movie');
    const original = h.jobs.get('movie');
    if (!original) throw new Error('Expected target');
    h.jobs.set('movie', { ...original, startBufferFull: true, failure: 'source' });
    await h.scheduler.tick();
    expect(h.scheduler.observe(actor, 'sheet')?.state).toBe('buffered');
    expect(h.jobs.get('movie')?.running).toBe(false);
  });

  it('pauses recovered orphan jobs before giving a new target bandwidth', async () => {
    const h = fixture();
    h.jobs.set('orphan', {
      targetId: 'orphan',
      running: true,
      downloadLimitBytesPerSecond: 0,
      complete: false,
      startBufferFull: false,
      favouriteThirdFull: false,
      searchComplete: false,
      readySeekOffsets: [],
      failure: null,
    });
    await h.scheduler.request(h.principal('a'), 'sheet', 'new');
    expect(h.trace[0]?.map((entry) => [entry.targetId, entry.running])).toEqual([
      ['orphan', false],
    ]);
    expect(h.trace.at(-1)?.some((entry) => entry.targetId === 'new' && entry.running)).toBe(true);
  });

  it('does not increase grants after an unconfirmed reduction', async () => {
    const h = fixture();
    const actor = h.principal('a');
    await h.scheduler.request(actor, 'one', 'one');
    h.apply.mockResolvedValueOnce([]);
    expect((await h.scheduler.request(actor, 'two', 'two')).state).toBe('queued');
    expect(h.jobs.has('two')).toBe(false);
    expect(h.scheduler.observe(actor, 'one')?.state).toBe('unavailable');
  });

  it('withdraws adult-policy revocations and makes shutdown confirmations explicit', async () => {
    const h = fixture();
    const actor = h.principal('a');
    await h.scheduler.request(actor, 'one', 'one');
    h.policies.set('a', { adult: false, group: 'household' });
    await h.scheduler.tick();
    expect(h.jobs.get('one')?.running).toBe(false);
    expect(h.scheduler.observe(actor, 'one')?.state).toBe('not_allowed');
    expect(await h.scheduler.stop()).toBe(true);
    expect((await h.scheduler.request(actor, 'two', 'two')).state).toBe('stopped');
  });

  it('keeps an unresolved control in its only slot after timeout', async () => {
    vi.useFakeTimers();
    vi.spyOn(AbortSignal, 'timeout').mockImplementation((delay) => {
      const controller = new AbortController();
      setTimeout(() => controller.abort(), delay);
      return controller.signal;
    });
    const h = fixture();
    const actor = h.principal('a');
    let settle: (value: readonly never[]) => void = () => undefined;
    h.apply.mockImplementationOnce(
      () =>
        new Promise<readonly never[]>((resolve) => {
          settle = resolve;
        }),
    );
    const request = h.scheduler.request(actor, 'one', 'one');
    await vi.advanceTimersByTimeAsync(101);
    expect((await request).state).toBe('unavailable');
    expect(await h.scheduler.tick()).toBe('busy');
    const stop = h.scheduler.stop();
    await vi.advanceTimersByTimeAsync(101);
    expect(await stop).toBe(false);
    expect(h.logger.warn).toHaveBeenCalledWith(
      { event: 'retrieval.scheduler.stop_unconfirmed' },
      'Retrieval scheduler stop timed out',
    );
    settle([]);
    await vi.runAllTimersAsync();
    expect(await h.scheduler.stop()).toBe(true);
  });

  it('forgets closed never-granted demands instead of refusing every new title', async () => {
    const h = fixture();
    h.scheduler.configure({ ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 0 });
    const actor = h.principal('a');
    for (let index = 0; index < 512; index += 1) {
      expect((await h.scheduler.request(actor, `c${index}`, `t${index}`)).state).toBe('queued');
      await h.scheduler.close(actor, `c${index}`);
    }
    expect((await h.scheduler.request(actor, 'next', 'fresh')).state).toBe('queued');
    expect(h.apply).not.toHaveBeenCalled();
  });

  it('keeps unfinished queued demand when the job table is full', async () => {
    const h = fixture();
    h.scheduler.configure({ ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 0 });
    for (let index = 0; index < 512; index += 1)
      await h.scheduler.request(h.principal(`u${index % 8}`), `c${index}`, `t${index}`);
    expect((await h.scheduler.request(h.principal('late'), 'c', 'fresh')).state).toBe('busy');
  });

  it('keeps scheduling when the engine retains more paused transfers than the job table', async () => {
    const h = fixture();
    const actor = h.principal('a');
    for (let index = 0; index < 513; index += 1) {
      await h.scheduler.request(actor, `c${index}`, `t${index}`);
      await h.scheduler.close(actor, `c${index}`);
    }
    expect(h.jobs.size).toBe(513);
    expect([...h.jobs.values()].every((job) => !job.running)).toBe(true);
    expect((await h.scheduler.request(actor, 'next', 'fresh')).state).toBe('retrieving');
    expect(h.jobs.get('fresh')?.running).toBe(true);
    expect(await h.scheduler.stop()).toBe(true);
    expect(h.jobs.get('fresh')?.running).toBe(false);
    expect(h.logger.warn).not.toHaveBeenCalled();
  });

  it('ignores untracked paused transfers so they never fill the job table', async () => {
    const h = fixture();
    for (let index = 0; index < 512; index += 1)
      h.jobs.set(`kept${index}`, pausedTransfer(`kept${index}`));
    const actor = h.principal('a');
    expect((await h.scheduler.request(actor, 'x', 'fresh')).state).toBe('retrieving');
    expect((await h.scheduler.request(actor, 'y', 'fresh2')).state).toBe('retrieving');
  });

  it('refuses an engine reply above the inventory bound without controlling anything', async () => {
    const h = fixture();
    for (let index = 0; index < 4097; index += 1)
      h.jobs.set(`r${index}`, pausedTransfer(`r${index}`));
    expect(await h.scheduler.tick()).toBe('unavailable');
    expect(h.apply).not.toHaveBeenCalled();
    expect(h.logger.warn).toHaveBeenCalledWith(
      { event: 'retrieval.scheduler.cycle_unconfirmed' },
      'Retrieval scheduling could not be confirmed',
    );
  });

  it('pauses a running orphan even when the job table is full', async () => {
    const h = fixture();
    h.scheduler.configure({ ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 0 });
    for (let index = 0; index < 512; index += 1)
      await h.scheduler.request(h.principal(`u${index % 8}`), `c${index}`, `t${index}`);
    h.jobs.set('orphan', {
      targetId: 'orphan',
      running: true,
      downloadLimitBytesPerSecond: 100,
      complete: false,
      startBufferFull: false,
      favouriteThirdFull: false,
      searchComplete: false,
      readySeekOffsets: [],
      failure: null,
    });
    expect(await h.scheduler.stop()).toBe(true);
    expect(h.jobs.get('orphan')?.running).toBe(false);
  });

  it('sends the reopened sheet timestamp before a paused job can be forgotten', async () => {
    const h = fixture();
    const a = h.principal('a');
    await h.scheduler.request(a, 'sheet', 'T');
    const started = h.jobs.get('T');
    if (!started) throw new Error('Expected started target');
    h.jobs.set('T', { ...started, startBufferFull: true });
    await h.scheduler.tick();
    expect(h.jobs.get('T')?.running).toBe(false);
    h.scheduler.configure({ ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 0 });
    for (let index = 0; index < 510; index += 1)
      await h.scheduler.request(h.principal(`u${index % 8}`), `c${index}`, `q${index}`);
    h.jobs.set('orphan', { ...pausedTransfer('orphan'), running: true });
    h.advance(60_000);
    h.trace.length = 0;
    expect((await h.scheduler.request(a, 'sheet', 'T')).state).toBe('buffered');
    expect(
      h.trace
        .flat()
        .some((control) => control.targetId === 'T' && control.lastSheetOpenedAt === 1_060_000),
    ).toBe(true);
    expect(h.jobs.get('orphan')?.running).toBe(false);
  });

  it('forgets a paused playback-only job once its demand is gone', async () => {
    const h = fixture();
    h.scheduler.configure({ ...DEFAULT_SCHEDULER_SETTINGS, linkBytesPerSecond: 0 });
    const a = h.principal('a');
    expect((await h.scheduler.request(a, 'p', 'P', 'playback')).state).toBe('queued');
    h.jobs.set('P', pausedTransfer('P'));
    await h.scheduler.tick();
    await h.scheduler.close(a, 'p');
    for (let index = 0; index < 511; index += 1)
      await h.scheduler.request(h.principal(`u${index % 8}`), `c${index}`, `q${index}`);
    expect((await h.scheduler.request(h.principal('late'), 'c', 'fresh')).state).toBe('queued');
  });

  it('caps one account per title so another account can still join it', async () => {
    const h = fixture();
    const a = h.principal('a');
    for (let index = 0; index < 8; index += 1)
      expect((await h.scheduler.request(a, `c${index}`, 'movie')).state).not.toBe('busy');
    expect(await h.scheduler.request(a, 'c8', 'movie')).toMatchObject({ state: 'busy' });
    expect((await h.scheduler.request(h.principal('b'), 'c0', 'movie')).state).not.toBe('busy');
  });

  it('bypasses a failure backoff only after half of it and never without a failure', async () => {
    const h = fixture();
    const actor = h.principal('a');
    await h.scheduler.request(actor, 'play', 'movie', 'playback');
    let calls = h.apply.mock.calls.length;
    await h.scheduler.retry(actor, 'play');
    expect(h.apply).toHaveBeenCalledTimes(calls);
    const original = h.jobs.get('movie');
    if (!original) throw new Error('Expected running target');
    h.jobs.set('movie', {
      ...original,
      failure: 'source',
      running: false,
      downloadLimitBytesPerSecond: 0,
    });
    await h.scheduler.tick();
    calls = h.apply.mock.calls.length;
    h.advance(499);
    expect(await h.scheduler.retry(actor, 'play')).toMatchObject({ retryAtMs: 1_001_000 });
    expect(h.apply).toHaveBeenCalledTimes(calls);
    h.advance(1);
    await h.scheduler.retry(actor, 'play');
    expect(h.apply.mock.calls.length).toBeGreaterThan(calls);
    expect(h.scheduler.observe(actor, 'play')).toMatchObject({
      state: 'source_unavailable',
      retryAtMs: 1_000_500 + 2000,
    });
    expect((await h.scheduler.retry(h.principal('b'), 'play')).state).toBe('not_allowed');
  });

  it('sends the owed pause to a failed playback-only job before it can be forgotten', async () => {
    const h = fixture();
    const actor = h.principal('a');
    await h.scheduler.request(actor, 'play', 'movie', 'playback');
    const original = h.jobs.get('movie');
    if (!original) throw new Error('Expected running target');
    h.jobs.set('movie', {
      ...original,
      failure: 'vpn',
      running: false,
      downloadLimitBytesPerSecond: 0,
    });
    h.trace.length = 0;
    await h.scheduler.tick();
    expect(h.trace.flat()).toMatchObject([
      { targetId: 'movie', running: false, lastSheetOpenedAt: null },
    ]);
    h.trace.length = 0;
    await h.scheduler.tick();
    expect(h.trace).toHaveLength(0);
  });

  it('uses a serial one-second timer and stops it before draining transfers', async () => {
    const h = fixture();
    let run: () => void = () => undefined;
    const clear = vi.fn();
    const stop = startRetrievalScheduler(h.scheduler, h.logger, {
      setInterval: (callback, delay) => {
        expect(delay).toBe(1000);
        run = callback;
        return 'timer';
      },
      clearInterval: clear,
    });
    run();
    await Promise.resolve();
    expect(await stop()).toBe(true);
    expect(clear).toHaveBeenCalledWith('timer');
  });
});
