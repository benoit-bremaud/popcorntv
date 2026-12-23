import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  RetrievalScheduler,
  DEFAULT_SCHEDULER_SETTINGS,
  startRetrievalScheduler,
} from './scheduler.js';
import type { RetrievalIntent } from './scheduling-policy.js';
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

type Harness = ReturnType<typeof fixture>;

/** A browser-leased consumer: it must renew within the lease or its demand lapses. */
function browser(
  h: Harness,
  actor: SchedulerPrincipal,
  consumerId: string,
  targetId: string,
  intent: RetrievalIntent = 'prefetch',
) {
  return h.scheduler.requestTarget(
    actor,
    consumerId,
    { existingId: targetId, create: () => targetId },
    intent,
    true,
  );
}

/** The engine now reports the target as paused by a source or VPN failure. */
function failJob(h: Harness, targetId: string, failure: 'source' | 'vpn'): void {
  const current = h.jobs.get(targetId);
  if (!current) throw new Error('Expected a tracked target');
  h.jobs.set(targetId, {
    ...current,
    running: false,
    downloadLimitBytesPerSecond: 0,
    failure,
  });
}

/** Browser `a` (lease ends at 1_060_000) and session `b` share `movie`, which fails at 1_059_000. */
async function sharedFailure(h: Harness) {
  const a = h.principal('a');
  const b = h.principal('b');
  await browser(h, a, 'sheet', 'movie');
  await h.scheduler.request(b, 'play', 'movie', 'playback');
  h.advance(59_000);
  failJob(h, 'movie', 'vpn');
  await h.scheduler.tick();
  return { a, b };
}

function fixture(maxConcurrent = 3, renew?: SchedulerEngine['renew']) {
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
    { inspect, apply, ...(renew ? { renew } : {}) },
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
  it('allows a slow creation cycle without extending shutdown', async () => {
    vi.useFakeTimers();
    vi.spyOn(AbortSignal, 'timeout').mockImplementation((ms) => {
      const controller = new AbortController();
      setTimeout(() => controller.abort(), ms);
      return controller.signal;
    });
    const h = fixture();
    const scheduler = new RetrievalScheduler(
      { inspect: h.inspect, apply: h.apply },
      () => ({ adult: true, group: 'household' }),
      h.logger,
      undefined,
      undefined,
      10_000,
      45_000,
    );
    h.inspect.mockImplementationOnce(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30_000));
      return { complete: true as const, jobs: [] };
    });
    const pending = scheduler.tick();
    await vi.advanceTimersByTimeAsync(30_001);
    expect(await pending).toBe('applied');
    expect(h.inspect).toHaveBeenLastCalledWith(expect.any(AbortSignal), false);
    h.inspect.mockImplementationOnce(() => new Promise(() => undefined));
    const stopping = scheduler.stop();
    await vi.advanceTimersByTimeAsync(10_001);
    expect(await stopping).toBe(false);
    expect(h.inspect).toHaveBeenLastCalledWith(expect.any(AbortSignal), true);
  });
  it('expires a late browser POST after a lost DELETE, pausing retrieval while retaining bytes', async () => {
    const h = fixture();
    const actor = h.principal('a');
    expect(await h.scheduler.close(actor, 'late')).toBe(false);
    await h.scheduler.requestTarget(
      actor,
      'late',
      { existingId: 'movie', create: () => 'movie' },
      'prefetch',
      true,
    );
    expect(h.jobs.get('movie')?.running).toBe(true);
    expect(h.scheduler.hasAuthorizedDemand('movie')).toBe(true);
    expect(h.scheduler.hasAuthorizedDemand('other')).toBe(false);
    h.policies.delete('a');
    expect(h.scheduler.hasAuthorizedDemand('movie')).toBe(false);
    h.principal('a');
    expect(h.scheduler.hasAuthorizedDemand('movie')).toBe(true);
    h.advance(60_000);
    expect(h.scheduler.hasAuthorizedDemand('movie')).toBe(false);
    await h.scheduler.tick();
    expect(h.scheduler.observe(actor, 'late')).toBeUndefined();
    expect(h.jobs.get('movie')?.running).toBe(false);
    expect(h.jobs.has('movie')).toBe(true);
  });

  it('renews live browser demand without refreshing the sheet age or reviving an expired lease', async () => {
    const h = fixture();
    const actor = h.principal('a');
    await h.scheduler.requestTarget(
      actor,
      'sheet',
      { existingId: 'movie', create: () => 'movie' },
      'prefetch',
      true,
    );
    const opened = h.trace.flat().at(-1)?.lastSheetOpenedAt;
    h.advance(59_000);
    expect(h.scheduler.renew(actor, 'sheet')).toBe(true);
    await h.scheduler.tick();
    expect(h.jobs.get('movie')?.running).toBe(true);
    expect(h.trace.flat().at(-1)?.lastSheetOpenedAt).toBe(opened);
    h.advance(60_000);
    expect(h.scheduler.renew(actor, 'sheet')).toBe(false);
    await h.scheduler.tick();
    expect(h.jobs.get('movie')?.running).toBe(false);
  });

  it('keeps session-owned playback after browser lease expiry and refuses ownership conversion', async () => {
    const h = fixture();
    const actor = h.principal('a');
    await h.scheduler.requestTarget(
      actor,
      'sheet',
      { existingId: 'movie', create: () => 'movie' },
      'prefetch',
      true,
    );
    await h.scheduler.request(actor, 'session', 'movie', 'playback');
    h.advance(60_000);
    await h.scheduler.tick();
    expect(h.jobs.get('movie')?.running).toBe(true);
    expect(h.scheduler.observe(actor, 'session')?.state).toBe('retrieving');
    expect(h.scheduler.renew(actor, 'session')).toBe(false);
    await expect(
      h.scheduler.requestTarget(
        actor,
        'session',
        { existingId: 'movie', create: () => 'movie' },
        'prefetch',
        true,
      ),
    ).rejects.toThrow('ownership');
  });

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

  it('revokes every profile of one account while preserving shared playback for another', async () => {
    const h = fixture();
    const a = h.principal('a');
    const sibling = h.principal('a', 'sibling');
    const b = h.principal('b');
    await h.scheduler.request(a, 'play', 'shared', 'playback');
    await h.scheduler.request(sibling, 'sheet', 'private');
    await h.scheduler.request(b, 'play', 'shared', 'playback');

    await h.scheduler.revokeAccount('a');

    expect(h.scheduler.observe(a, 'play')).toBeUndefined();
    expect(h.scheduler.observe(sibling, 'sheet')).toBeUndefined();
    expect(h.jobs.get('private')?.running).toBe(false);
    expect(h.jobs.get('shared')?.running).toBe(true);
    expect(h.scheduler.hasAuthorizedDemand('shared')).toBe(true);
    await h.scheduler.revokeAccount('b');
    expect(h.jobs.get('shared')?.running).toBe(false);
  });

  it('ignores late seeks and reconciliation after shutdown', async () => {
    const h = fixture();
    const actor = h.principal('a');
    await h.scheduler.request(actor, 'play', 'movie', 'playback');
    expect(await h.scheduler.stop()).toBe(true);
    const cycles = h.inspect.mock.calls.length;
    expect(h.scheduler.hasAuthorizedDemand('movie')).toBe(false);
    expect((await h.scheduler.seek(actor, 'play', 4096)).state).toBe('stopped');
    expect((await h.scheduler.seek(actor, 'closed', 4096)).state).toBe('stopped');
    await h.scheduler.revokeAccount('a');
    expect(await h.scheduler.tick()).toBe('stopped');
    expect(h.inspect).toHaveBeenCalledTimes(cycles);
    expect(h.jobs.get('movie')?.running).toBe(false);
  });

  it.each([-1, 0.5, Number.MAX_SAFE_INTEGER + 1])(
    'rejects invalid seek offset %s without replacing the active window',
    async (offset) => {
      const h = fixture();
      const actor = h.principal('a');
      await h.scheduler.request(actor, 'play', 'movie', 'playback');
      await h.scheduler.seek(actor, 'play', 4096);
      await expect(h.scheduler.seek(actor, 'play', offset)).rejects.toThrow(RangeError);
      await h.scheduler.tick();
      expect(h.trace.flat().at(-1)?.seekOffsets).toEqual([4096]);
    },
  );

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

  it('stops without a timeout warning when an in-flight engine call rejects on abort', async () => {
    const h = fixture();
    const actor = h.principal('a');
    h.apply.mockImplementationOnce(
      (_controls, signal) =>
        new Promise<never>((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new Error('aborted')), { once: true });
        }),
    );
    const request = h.scheduler.request(actor, 'one', 'one');
    await vi.waitFor(() => expect(h.apply).toHaveBeenCalled());
    expect(await h.scheduler.stop()).toBe(true);
    await request.catch(() => undefined);
    expect(h.logger.warn).not.toHaveBeenCalledWith(
      { event: 'retrieval.scheduler.stop_unconfirmed' },
      'Retrieval scheduler stop timed out',
    );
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

it('renews finite authority on stable reconciled ticks without replaying transfer commands', async () => {
  const renew = vi.fn<NonNullable<SchedulerEngine['renew']>>(async () => true);
  const h = fixture(3, renew);
  const actor = h.principal('owner');
  await h.scheduler.requestTarget(
    actor,
    'sheet',
    { existingId: 'movie', create: () => 'movie' },
    'prefetch',
    true,
  );
  expect(renew).toHaveBeenCalledTimes(1);
  h.apply.mockClear();
  renew.mockClear();
  expect(await h.scheduler.tick()).toBe('applied');
  expect(h.apply).not.toHaveBeenCalled();
  expect(renew).toHaveBeenCalledExactlyOnceWith(
    expect.arrayContaining([
      expect.objectContaining({
        targetId: 'movie',
        running: true,
        downloadLimitBytesPerSecond: 700,
      }),
    ]),
    expect.any(AbortSignal),
  );
  h.inspect.mockRejectedValueOnce(new Error('Unconfirmed inventory'));
  renew.mockClear();
  expect(await h.scheduler.tick()).toBe('unavailable');
  expect(renew).not.toHaveBeenCalled();
});

it('reports failed authority renewal without issuing another transfer command', async () => {
  const renew = vi.fn<NonNullable<SchedulerEngine['renew']>>(async () => true);
  const h = fixture(3, renew);
  const actor = h.principal('owner');
  await h.scheduler.requestTarget(
    actor,
    'sheet',
    { existingId: 'movie', create: () => 'movie' },
    'prefetch',
    true,
  );
  renew.mockResolvedValue(false);
  h.apply.mockClear();
  expect(await h.scheduler.tick()).toBe('unavailable');
  expect(h.apply).not.toHaveBeenCalled();
});

describe('browser lease expiry and shared retry timing', () => {
  it('keeps the backoff of a job another live interest holds, and lets that interest drive it', async () => {
    const h = fixture();
    const { a, b } = await sharedFailure(h);
    expect(h.scheduler.observe(b, 'play')).toMatchObject({
      state: 'vpn_unavailable',
      retryAtMs: 1_060_500 - 500,
    });
    const calls = h.apply.mock.calls.length;
    h.advance(1000);
    await h.scheduler.tick();
    expect(h.scheduler.observe(a, 'sheet')).toBeUndefined();
    expect(h.apply.mock.calls.length).toBeGreaterThan(calls);
    expect(h.scheduler.observe(b, 'play')).toMatchObject({
      state: 'vpn_unavailable',
      retryAtMs: 1_060_000 + 2000,
    });
  });

  it('does not touch the backoff, nor send a command, when the lease expires before the retry is due', async () => {
    const h = fixture();
    const a = h.principal('a');
    const b = h.principal('b');
    await browser(h, a, 'sheet', 'movie');
    await h.scheduler.request(b, 'play', 'movie', 'playback');
    h.advance(59_500);
    failJob(h, 'movie', 'vpn');
    await h.scheduler.tick();
    const calls = h.apply.mock.calls.length;
    h.advance(500);
    await h.scheduler.tick();
    expect(h.scheduler.observe(a, 'sheet')).toBeUndefined();
    expect(h.scheduler.observe(b, 'play')).toMatchObject({
      state: 'vpn_unavailable',
      retryAtMs: 1_060_500,
    });
    expect(h.apply).toHaveBeenCalledTimes(calls);
  });

  it.each([
    { at: 59_999, bypassed: true },
    { at: 60_000, bypassed: false },
  ])(
    'lets the lease owner retry early only while the lease is live (at +$at ms)',
    async ({ at, bypassed }) => {
      const h = fixture();
      const { a, b } = await sharedFailure(h);
      const calls = h.apply.mock.calls.length;
      h.advance(at - 59_000);
      const status = await h.scheduler.retry(a, 'sheet');
      if (bypassed) {
        expect(h.apply.mock.calls.length).toBeGreaterThan(calls);
        expect(status).toMatchObject({ state: 'vpn_unavailable', retryAtMs: 1_059_999 + 2000 });
      } else {
        expect(status.state).toBe('not_allowed');
        expect(h.apply).toHaveBeenCalledTimes(calls);
        expect(h.scheduler.observe(b, 'play')).toMatchObject({ retryAtMs: 1_060_000 });
      }
    },
  );

  it('lets the remaining interest retry early once the other one expired', async () => {
    const h = fixture();
    const { b } = await sharedFailure(h);
    const calls = h.apply.mock.calls.length;
    h.advance(1000);
    expect((await h.scheduler.retry(b, 'play')).state).toBe('vpn_unavailable');
    expect(h.apply.mock.calls.length).toBeGreaterThan(calls);
  });

  it('keeps the failure history on the job so a later consumer inherits the escalated backoff', async () => {
    const h = fixture();
    const a = h.principal('a');
    await browser(h, a, 'sheet', 'movie');
    h.advance(59_000);
    failJob(h, 'movie', 'source');
    await h.scheduler.tick();
    h.advance(1000);
    const late = h.principal('c');
    expect(await h.scheduler.request(late, 'sheet', 'movie')).toMatchObject({
      state: 'source_unavailable',
      retryAtMs: 1_060_000 + 2000,
    });
    expect(h.scheduler.observe(a, 'sheet')).toBeUndefined();
  });
});

describe('browser lease expiry and shared seek state', () => {
  async function seekers(h: Harness, firstOffset: number, secondOffset: number) {
    const a = h.principal('a');
    const b = h.principal('b');
    await browser(h, a, 'sheet', 'movie', 'early_play');
    await h.scheduler.seek(a, 'sheet', firstOffset);
    await h.scheduler.request(b, 'play', 'movie', 'playback');
    await h.scheduler.seek(b, 'play', secondOffset);
    return { a, b };
  }
  const lastOffsets = (h: Harness) => [...(h.trace.flat().at(-1)?.seekOffsets ?? [])].sort();

  it('asks for every live consumer window, then only for the remaining consumer once one expires', async () => {
    const h = fixture();
    const { a, b } = await seekers(h, 8192, 4096);
    expect(lastOffsets(h)).toEqual([4096, 8192]);
    h.advance(60_000);
    await h.scheduler.tick();
    expect(lastOffsets(h)).toEqual([4096]);
    expect(h.jobs.get('movie')?.running).toBe(true);
    expect(h.scheduler.observe(b, 'play')?.state).toBe('retrieving');
    expect(h.scheduler.observe(a, 'sheet')).toBeUndefined();
  });

  it('refuses a seek from an expired consumer without altering the shared windows', async () => {
    const h = fixture();
    const { a } = await seekers(h, 8192, 4096);
    h.advance(60_000);
    await h.scheduler.tick();
    const commands = h.trace.length;
    expect((await h.scheduler.seek(a, 'sheet', 12_288)).state).toBe('not_allowed');
    expect(h.trace).toHaveLength(commands);
    expect(lastOffsets(h)).toEqual([4096]);
  });

  it('sends no command when the expired consumer asked for the window another one still needs', async () => {
    const h = fixture();
    await seekers(h, 8192, 8192);
    const commands = h.trace.length;
    h.advance(60_000);
    await h.scheduler.tick();
    expect(h.trace).toHaveLength(commands);
    expect(lastOffsets(h)).toEqual([8192]);
  });

  it('starts a re-posted expired consumer without its old window', async () => {
    const h = fixture();
    const { a } = await seekers(h, 8192, 4096);
    h.advance(60_000);
    await h.scheduler.tick();
    await browser(h, a, 'sheet', 'movie', 'early_play');
    expect(lastOffsets(h)).toEqual([4096]);
    expect(h.scheduler.observe(a, 'sheet')?.state).toBe('retrieving');
  });
});

describe('engine grant renewal', () => {
  const newRenew = () => vi.fn<NonNullable<SchedulerEngine['renew']>>(async () => true);
  const renewedTargets = (renew: ReturnType<typeof newRenew>) =>
    renew.mock.lastCall?.[0].map((control) => control.targetId);

  it('renews a frozen set of the granted controls only after the cycle commands are acknowledged', async () => {
    const renew = newRenew();
    const h = fixture(3, renew);
    await h.scheduler.request(h.principal('a'), 'sheet', 'movie');
    const controls = renew.mock.lastCall?.[0];
    expect(controls).toMatchObject([{ targetId: 'movie', running: true }]);
    expect(Object.isFrozen(controls)).toBe(true);
    expect(h.apply.mock.invocationCallOrder.at(-1)).toBeLessThan(
      renew.mock.invocationCallOrder[0] ?? 0,
    );
  });

  it.each([
    {
      name: 'an empty acknowledgement',
      arm: (h: Harness) => h.apply.mockResolvedValueOnce([]),
    },
    {
      name: 'a rejected command',
      arm: (h: Harness) => h.apply.mockRejectedValueOnce(new Error('engine down')),
    },
    {
      name: 'an acknowledgement with a forged token',
      arm: (h: Harness) =>
        h.apply.mockImplementationOnce(async (controls) =>
          controls.map((control) => ({
            token: 'forged',
            observation: pausedTransfer(control.targetId),
          })),
        ),
    },
    {
      name: 'an unavailable inventory',
      arm: (h: Harness) => h.inspect.mockRejectedValueOnce(new Error('inventory down')),
    },
    {
      name: 'a duplicated transfer identity',
      arm: (h: Harness) =>
        h.inspect.mockResolvedValueOnce({
          complete: true,
          jobs: [pausedTransfer('twin'), pausedTransfer('twin')],
        }),
    },
  ])('never renews on $name, and renews once the retried cycle is confirmed', async ({ arm }) => {
    const renew = newRenew();
    const h = fixture(3, renew);
    const actor = h.principal('a');
    arm(h);
    await h.scheduler.request(actor, 'sheet', 'movie');
    expect(renew).not.toHaveBeenCalled();
    expect(await h.scheduler.tick()).toBe('applied');
    expect(renew).toHaveBeenCalledOnce();
    expect(h.apply.mock.invocationCallOrder.at(-1)).toBeLessThan(
      renew.mock.invocationCallOrder[0] ?? 0,
    );
  });

  it('re-plans instead of renewing a start the engine refused, then renews only confirmed grants', async () => {
    const renew = newRenew();
    const h = fixture(3, renew);
    const actor = h.principal('a');
    await h.scheduler.request(actor, 'one', 'one');
    renew.mockClear();
    const engine = h.apply.getMockImplementation();
    if (!engine) throw new Error('Expected the fixture engine');
    // The engine refuses only the start of `two`; every other command behaves as usual.
    h.apply.mockImplementation(async (controls, signal) =>
      (await engine(controls, signal)).map((reply) => {
        if (reply.observation.targetId !== 'two' || !reply.observation.running) return reply;
        const observation = { ...pausedTransfer('two'), failure: 'source' as const };
        h.jobs.set('two', observation);
        return { token: reply.token, observation };
      }),
    );
    await h.scheduler.request(actor, 'two', 'two');
    expect(
      h.apply.mock.calls.some(([controls]) =>
        controls.some((control) => control.targetId === 'two' && control.running),
      ),
    ).toBe(true);
    expect(renew).not.toHaveBeenCalled();
    expect(h.jobs.get('two')).toMatchObject({ running: false, failure: 'source' });
    expect(await h.scheduler.tick()).toBe('applied');
    expect(renew).toHaveBeenCalledOnce();
    expect(renewedTargets(renew)).toEqual(['one']);
    expect(renew.mock.lastCall?.[0]).toMatchObject([
      { running: true, downloadLimitBytesPerSecond: 700 },
    ]);
  });

  it.each(['unlimited', 'over budget', 'paused without failure'] as const)(
    'withholds renewal for a start reported as %s and recovers after reconciliation',
    async (reply) => {
      const renew = newRenew();
      const h = fixture(3, renew);
      const actor = h.principal('a');
      h.apply.mockImplementationOnce(async (controls) =>
        controls.map((control) => ({
          token: control.token,
          observation: {
            ...pausedTransfer(control.targetId),
            running: reply !== 'paused without failure',
            downloadLimitBytesPerSecond:
              reply === 'over budget' ? control.downloadLimitBytesPerSecond + 1 : 0,
          },
        })),
      );

      const result = await h.scheduler.request(actor, 'sheet', 'movie');
      expect(result.state).toBe('unavailable');
      expect(renew).not.toHaveBeenCalled();

      await h.scheduler.tick();
      expect(renewedTargets(renew)).toEqual(['movie']);
      expect(h.jobs.get('movie')?.running).toBe(true);
      expect(h.scheduler.observe(actor, 'sheet')?.state).toBe('retrieving');
    },
  );

  it('caps a transfer left running without a limit before it starts another one', async () => {
    const h = fixture();
    const actor = h.principal('a');
    h.apply.mockImplementationOnce(async (controls) =>
      controls.map(({ token, targetId }) => {
        const observation = { ...pausedTransfer(targetId), running: true };
        h.jobs.set(targetId, observation);
        return { token, observation };
      }),
    );
    expect((await h.scheduler.request(actor, 'sheet', 'one')).state).toBe('unavailable');
    await h.scheduler.request(actor, 'other', 'two');
    const limited = { running: true, downloadLimitBytesPerSecond: expect.any(Number) };
    expect(h.trace).toMatchObject([
      [{ targetId: 'one', ...limited }],
      [{ targetId: 'two', ...limited }],
    ]);
    // Zero means unlimited for the client.
    expect(h.trace.flat().every((control) => control.downloadLimitBytesPerSecond > 0)).toBe(true);
  });

  it('never renews while a reduction is unconfirmed', async () => {
    const renew = newRenew();
    const h = fixture(3, renew);
    const actor = h.principal('a');
    await h.scheduler.request(actor, 'one', 'one');
    renew.mockClear();
    h.apply.mockResolvedValueOnce([]);
    await h.scheduler.request(actor, 'two', 'two');
    expect(renew).not.toHaveBeenCalled();
  });

  it.each([
    {
      name: 'refuses',
      arm: (renew: ReturnType<typeof newRenew>) => renew.mockResolvedValueOnce(false),
      warned: false,
    },
    {
      name: 'throws',
      arm: (renew: ReturnType<typeof newRenew>) => renew.mockRejectedValueOnce(new Error('down')),
      warned: true,
    },
  ])(
    'replays no transfer command when the engine $name a renewal, then renews on the next tick',
    async ({ arm, warned }) => {
      const renew = newRenew();
      const h = fixture(3, renew);
      await browser(h, h.principal('a'), 'sheet', 'movie');
      h.apply.mockClear();
      h.logger.warn.mockClear();
      renew.mockClear();
      arm(renew);
      expect(await h.scheduler.tick()).toBe('unavailable');
      expect(h.logger.warn).toHaveBeenCalledTimes(warned ? 1 : 0);
      expect(await h.scheduler.tick()).toBe('applied');
      expect(h.apply).not.toHaveBeenCalled();
      expect(renew).toHaveBeenCalledTimes(2);
    },
  );

  it('renews only the granted targets, never a queued one', async () => {
    const renew = newRenew();
    const h = fixture(1, renew);
    await h.scheduler.request(h.principal('a'), 'sheet', 'one');
    await h.scheduler.request(h.principal('b'), 'sheet', 'two');
    expect(renewedTargets(renew)).toEqual(['one']);
  });

  it('stops renewing the target of an account whose policy was revoked', async () => {
    const renew = newRenew();
    const h = fixture(3, renew);
    await h.scheduler.request(h.principal('a'), 'sheet', 'one');
    await h.scheduler.request(h.principal('b'), 'sheet', 'two');
    expect(renewedTargets(renew)?.sort()).toEqual(['one', 'two']);
    h.policies.set('a', { adult: false, group: 'household' });
    await h.scheduler.tick();
    expect(renewedTargets(renew)).toEqual(['two']);
  });

  it('stops renewing a target once its last browser lease expired', async () => {
    const renew = newRenew();
    const h = fixture(3, renew);
    await browser(h, h.principal('a'), 'sheet', 'movie');
    expect(renewedTargets(renew)).toEqual(['movie']);
    h.advance(60_000);
    expect(await h.scheduler.tick()).toBe('applied');
    expect(renewedTargets(renew)).toEqual([]);
  });
});

describe('browser lease expiry owes the pause', () => {
  it('sends the pause carrying the sheet timestamp once the last interest expires, and only once', async () => {
    const h = fixture();
    await browser(h, h.principal('a'), 'sheet', 'movie');
    h.advance(60_000);
    h.trace.length = 0;
    await h.scheduler.tick();
    expect(h.trace.flat()).toMatchObject([
      { targetId: 'movie', running: false, lastSheetOpenedAt: 1_000_000 },
    ]);
    expect(h.jobs.get('movie')?.running).toBe(false);
    expect(h.jobs.has('movie')).toBe(true);
    h.trace.length = 0;
    await h.scheduler.tick();
    expect(h.trace).toHaveLength(0);
  });

  it('keeps owing the pause until the engine acknowledges it', async () => {
    const h = fixture();
    await browser(h, h.principal('a'), 'sheet', 'movie');
    h.advance(60_000);
    h.apply.mockResolvedValueOnce([]);
    expect(await h.scheduler.tick()).toBe('unavailable');
    expect(h.jobs.get('movie')?.running).toBe(true);
    expect(await h.scheduler.tick()).toBe('applied');
    expect(h.jobs.get('movie')?.running).toBe(false);
  });

  it('does not pause a job another interest still holds', async () => {
    const h = fixture();
    await browser(h, h.principal('a'), 'sheet', 'movie');
    await h.scheduler.request(h.principal('b'), 'play', 'movie', 'playback');
    h.advance(60_000);
    h.trace.length = 0;
    await h.scheduler.tick();
    expect(h.trace.flat().some((control) => !control.running)).toBe(false);
    expect(h.jobs.get('movie')?.running).toBe(true);
  });

  it('still sends the pause when the engine reports a failure after the last lease expired', async () => {
    const h = fixture();
    await browser(h, h.principal('a'), 'sheet', 'movie');
    h.advance(60_000);
    failJob(h, 'movie', 'vpn');
    h.trace.length = 0;
    await h.scheduler.tick();
    expect(h.trace.flat()).toMatchObject([{ targetId: 'movie', running: false }]);
  });

  it('does not forget the running job under job-table pressure before its pause is sent', async () => {
    const h = fixture();
    await browser(h, h.principal('a'), 'sheet', 'movie');
    for (let index = 0; index < 511; index += 1)
      await h.scheduler.request(h.principal(`u${index % 8}`), `c${index}`, `t${index}`);
    h.advance(60_000);
    expect((await h.scheduler.request(h.principal('late'), 'c', 'fresh')).state).toBe('busy');
    expect(h.jobs.get('movie')?.running).toBe(true);
    h.trace.length = 0;
    await h.scheduler.tick();
    expect(h.trace.flat().some((c) => c.targetId === 'movie' && !c.running)).toBe(true);
    expect(h.jobs.get('movie')?.running).toBe(false);
  });
});
