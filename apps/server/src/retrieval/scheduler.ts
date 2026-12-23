import { randomUUID } from 'node:crypto';
import type { FastifyBaseLogger } from 'fastify';
import type { RetrievalQueueStatus } from '@popcorntv/shared';
import { RETRIEVAL_CONSUMER_LEASE_MS } from '@popcorntv/shared';
import { startSerialTimer } from '../timer.js';
import type { TimerFns } from '../timer.js';
import {
  planRetrievals,
  retrievalGoalSatisfied,
  RETRIEVAL_PRIORITIES,
  validateSchedulingLimits,
} from './scheduling-policy.js';
import type {
  QueueReason,
  RetrievalGoal,
  RetrievalIntent,
  ScheduledProgress,
  ScheduledSelection,
  SchedulingCandidate,
  SchedulingLimits,
  SchedulingPlan,
} from './scheduling-policy.js';

/** Constructed by authenticated routes; the authorizer must verify profile ownership too. */
export interface SchedulerPrincipal {
  readonly accountId: string;
  readonly profileId: string;
}

/** Explicit owner-controlled policy, not inferred from a username or viewer role. */
export interface RetrievalAccountPolicy {
  readonly adult: boolean;
  readonly group: 'household' | 'guest';
  readonly activeLimit?: number;
}

export interface SchedulerObservation extends ScheduledProgress {
  readonly targetId: string;
  readonly running: boolean;
  /** Zero on a running old job means unlimited and must be corrected before new grants. */
  readonly downloadLimitBytesPerSecond: number;
  readonly failure: 'source' | 'vpn' | null;
}

export interface SchedulerControl {
  readonly targetId: string;
  readonly token: string;
  readonly running: boolean;
  readonly intent: RetrievalIntent;
  readonly goal: RetrievalGoal;
  readonly downloadLimitBytesPerSecond: number;
  readonly seekOffsets: readonly number[];
  readonly lastSheetOpenedAt: number | null;
}

/**
 * Owns selected-source admission, bounded cache/VPN control and exact transfer recovery.
 * The complete inventory contains only this application's owned targets. Applying a pause
 * retains bytes, and acknowledgement must describe the actual applied limit/state. Limits
 * are installed before a transfer starts. Observed progress is locally verified by cache.
 */
export interface SchedulerEngine {
  /** Finite grants renew only after the whole cycle has reconciled; uncertain work gets no heartbeat. */
  renew?(controls: readonly SchedulerControl[], signal: AbortSignal): Promise<boolean>;
  inspect(
    signal: AbortSignal,
    stopping?: boolean,
  ): Promise<{ readonly complete: true; readonly jobs: readonly SchedulerObservation[] }>;
  apply(
    controls: readonly SchedulerControl[],
    signal: AbortSignal,
  ): Promise<
    readonly {
      readonly token: string;
      readonly observation: SchedulerObservation;
    }[]
  >;
}

export interface SchedulerSettings extends SchedulingLimits {
  readonly householdLimit: number;
  readonly guestLimit: number;
}

/** Default bandwidth is 70%; a missing link measurement permits no retrieval. */
export const DEFAULT_SCHEDULER_SETTINGS: SchedulerSettings = {
  linkBytesPerSecond: 0,
  bandwidthPercent: 70,
  maxConcurrent: 3,
  householdLimit: 3,
  guestLimit: 2,
};

/** Consumer-private display state, never permission to read sparse or unverified media. */
export type RetrievalScheduleStatus = RetrievalQueueStatus;

interface Interest extends SchedulerPrincipal {
  expiresAtMs: number | null;
  readonly key: string;
  readonly consumerId: string;
  readonly targetId: string;
  readonly sequence: number;
  intent: RetrievalIntent;
  seekOffset: number | null;
}

interface RequestedTarget {
  readonly existingId: string | undefined;
  readonly create: () => string;
}

interface Job {
  readonly targetId: string;
  observation: SchedulerObservation | undefined;
  mayRun: boolean;
  unconfirmed: boolean;
  rate: number;
  lastSheetOpenedAt: number | null;
  signature: string | undefined;
  /** The last acknowledged control asked the engine to run; a pause is still owed if it failed. */
  lastControlRunning: boolean;
  failures: number;
  retryAtMs: number;
  failedAtMs: number;
  touchedAt: number;
}

type TickState = 'applied' | 'busy' | 'unavailable' | 'stopped';
const MAX_JOBS = 512;
/** Browser demand requires renewal; playback demand remains owned by the server session. */
export const BROWSER_RETRIEVAL_LEASE_MS = RETRIEVAL_CONSUMER_LEASE_MS;
// Fail-closed bound on an engine reply, the cache's own generation limit (cache-files.ts).
// MAX_JOBS bounds admission of new targets; untracked paused transfers are ignored.
const MAX_INVENTORY = 4096;
const MAX_CONSUMERS = 4096;
const MAX_ACCOUNT_CONSUMERS = 64;
const MAX_TARGET_CONSUMERS = 64;
/** One account cannot fill a shared title and lock the other accounts out of it. */
const MAX_ACCOUNT_TARGET_CONSUMERS = 8;
const EMPTY: ScheduledProgress = {
  complete: false,
  startBufferFull: false,
  favouriteThirdFull: false,
  searchComplete: false,
  readySeekOffsets: [],
};

function identity(value: string): void {
  if (typeof value !== 'string' || !/^[A-Za-z0-9_-]{1,128}$/.test(value))
    throw new RangeError('Invalid scheduler identity');
}

function key(principal: SchedulerPrincipal, consumerId: string): string {
  identity(principal.accountId);
  identity(principal.profileId);
  identity(consumerId);
  return `${principal.accountId}:${principal.profileId}:${consumerId}`;
}

function assertSameConsumer(
  existing: Interest,
  targetId: string | undefined,
  browserLease: boolean,
): void {
  if ((existing.expiresAtMs !== null) !== browserLease)
    throw new RangeError('Consumer ownership cannot change');
  if (existing.targetId !== targetId) throw new RangeError('Consumer target cannot change');
}

function settings(value: SchedulerSettings): SchedulerSettings {
  validateSchedulingLimits(value);
  if (
    ![value.householdLimit, value.guestLimit].every(
      (limit) => Number.isInteger(limit) && limit >= 1 && limit <= 32,
    )
  )
    throw new RangeError('Invalid account retrieval limits');
  return Object.freeze({ ...value });
}

function observation(value: SchedulerObservation): SchedulerObservation {
  identity(value.targetId);
  if (
    typeof value.running !== 'boolean' ||
    !Number.isSafeInteger(value.downloadLimitBytesPerSecond) ||
    value.downloadLimitBytesPerSecond < 0 ||
    ![null, 'source', 'vpn'].includes(value.failure) ||
    ![value.complete, value.startBufferFull, value.favouriteThirdFull, value.searchComplete].every(
      (flag) => typeof flag === 'boolean',
    ) ||
    !Array.isArray(value.readySeekOffsets) ||
    value.readySeekOffsets.length > MAX_TARGET_CONSUMERS ||
    !value.readySeekOffsets.every((offset) => Number.isSafeInteger(offset) && offset >= 0)
  )
    throw new RangeError('Invalid scheduler observation');
  return Object.freeze({ ...value, readySeekOffsets: Object.freeze([...value.readySeekOffsets]) });
}

async function untilAborted<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
  let cancel: () => void = () => undefined;
  const cancelled = new Promise<never>((_resolve, reject) => {
    cancel = () => reject(new Error('scheduler operation cancelled'));
    signal.addEventListener('abort', cancel, { once: true });
    if (signal.aborted) cancel();
  });
  try {
    return await Promise.race([operation, cancelled]);
  } finally {
    signal.removeEventListener('abort', cancel);
  }
}

/**
 * One desired-state coordinator, with finite queue/control work and no media/source IO of
 * its own. Stop/reduce acknowledgements precede every new or increased bandwidth grant.
 * An unresolved engine operation retains its slot after timeout; polling cannot accumulate
 * detached work. An application must inject a qualified engine and explicit account policy.
 */
export class RetrievalScheduler {
  private readonly interests = new Map<string, Interest>();
  private readonly jobs = new Map<string, Job>();
  private readonly abort = new AbortController();
  private active: Promise<TickState> | undefined;
  private closed = false;
  private sequence = 0;
  private configuration: SchedulerSettings;
  private queued = new Map<string, QueueReason>();

  constructor(
    private readonly engine: SchedulerEngine,
    private readonly authorize: (
      principal: SchedulerPrincipal,
    ) => RetrievalAccountPolicy | undefined,
    private readonly logger: Pick<FastifyBaseLogger, 'warn'>,
    initial: SchedulerSettings = DEFAULT_SCHEDULER_SETTINGS,
    private readonly now: () => number = Date.now,
    private readonly timeoutMs = 10_000,
    private readonly cycleTimeoutMs = timeoutMs,
  ) {
    this.configuration = settings(initial);
    if (!Number.isSafeInteger(cycleTimeoutMs) || cycleTimeoutMs < 1 || cycleTimeoutMs > 60_000)
      throw new RangeError('Invalid scheduler cycle timeout');
    if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 60_000)
      throw new RangeError('Invalid scheduler control timeout');
  }

  /** Checks explicit adult/profile policy before an HTTP request creates a durable target. */
  canRequest(principal: SchedulerPrincipal): boolean {
    identity(principal.accountId);
    identity(principal.profileId);
    return !this.closed && this.policy(principal) !== undefined;
  }

  /** Never revive expired, withdrawn or no longer authorized interests during source IO. */
  hasAuthorizedDemand(targetId: string): boolean {
    if (this.closed) return false;
    const now = this.time();
    for (const interest of this.interests.values()) {
      if (
        interest.targetId === targetId &&
        (interest.expiresAtMs === null || interest.expiresAtMs > now) &&
        this.policy(interest)
      )
        return true;
    }
    return false;
  }

  /** Refreshes a sheet timestamp without creating another transfer or resetting queue order. */
  async request(
    principal: SchedulerPrincipal,
    consumerId: string,
    targetId: string,
    intent: RetrievalIntent = 'prefetch',
  ): Promise<RetrievalScheduleStatus> {
    return this.requestTarget(
      principal,
      consumerId,
      { existingId: targetId, create: () => targetId },
      intent,
    );
  }

  /** In-memory admission bounds for one more consumer of a known or new target. */
  private saturated(principal: SchedulerPrincipal, targetId: string | undefined): boolean {
    const interests = [...this.interests.values()];
    const sharing = interests.filter((item) => item.targetId === targetId);
    const owned = interests.filter((item) => item.accountId === principal.accountId);
    return (
      ((targetId === undefined || !this.jobs.has(targetId)) && this.jobs.size >= MAX_JOBS) ||
      this.interests.size >= MAX_CONSUMERS ||
      sharing.length >= MAX_TARGET_CONSUMERS ||
      sharing.filter((item) => item.accountId === principal.accountId).length >=
        MAX_ACCOUNT_TARGET_CONSUMERS ||
      owned.filter((item) => !this.satisfied(item)).length >= MAX_ACCOUNT_CONSUMERS
    );
  }

  /** Records one admitted consumer, creating its durable target only once it can be sequenced. */
  private enroll(
    interest: Omit<Interest, 'targetId' | 'sequence'>,
    target: RequestedTarget,
  ): string {
    if (!Number.isSafeInteger(this.sequence + 1))
      throw new RangeError('Scheduler sequence exhausted');
    const targetId = target.existingId ?? target.create();
    identity(targetId);
    this.interests.set(interest.key, { ...interest, targetId, sequence: this.sequence++ });
    return targetId;
  }

  /** Reserves bounded in-memory admission before synchronously creating a durable target. */
  async requestTarget(
    principal: SchedulerPrincipal,
    consumerId: string,
    target: RequestedTarget,
    intent: RetrievalIntent = 'prefetch',
    browserLease = false,
  ): Promise<RetrievalScheduleStatus> {
    if (this.closed) return this.status('stopped');
    const id = key(principal, consumerId);
    let targetId = target.existingId;
    if (targetId !== undefined) identity(targetId);
    if (!Object.hasOwn(RETRIEVAL_PRIORITIES, intent))
      throw new RangeError('Invalid retrieval intent');
    if (!this.policy(principal)) return this.status('not_allowed');
    this.expire();
    const existing = this.interests.get(id);
    if (existing) assertSameConsumer(existing, targetId, browserLease);
    const at = this.time();
    const expiresAtMs = browserLease ? at + BROWSER_RETRIEVAL_LEASE_MS : null;
    if (existing) {
      if (RETRIEVAL_PRIORITIES[intent] > RETRIEVAL_PRIORITIES[existing.intent])
        existing.intent = intent;
      existing.expiresAtMs = expiresAtMs;
    } else {
      this.prune();
      if (this.saturated(principal, targetId)) return this.status('busy', null, at + 1000);
      targetId = this.enroll(
        { ...principal, key: id, consumerId, intent, seekOffset: null, expiresAtMs },
        target,
      );
    }
    // Existing consumers necessarily matched a defined identity above.
    if (targetId === undefined) throw new Error('Missing admitted target');
    const job = this.job(targetId);
    job.touchedAt = at;
    if (intent === 'prefetch' || intent === 'early_play') job.lastSheetOpenedAt = at;
    await this.tick();
    return this.observe(principal, consumerId) ?? this.status('stopped');
  }

  /** Acknowledges demand removal, not terminal transfer proof; shared consumers remain. */
  async close(principal: SchedulerPrincipal, consumerId: string): Promise<boolean> {
    const removed = this.interests.delete(key(principal, consumerId));
    if (removed && !this.closed) await this.tick();
    return removed;
  }

  /** Renews only an unexpired owned browser lease, without touching sheet age or granting work. */
  renew(principal: SchedulerPrincipal, consumerId: string): boolean {
    this.expire();
    const interest = this.interests.get(key(principal, consumerId));
    if (this.closed || !this.policy(principal) || typeof interest?.expiresAtMs !== 'number')
      return false;
    interest.expiresAtMs = this.time() + BROWSER_RETRIEVAL_LEASE_MS;
    return true;
  }

  /** A missing seek window joins the transfer's priority list; it never grants byte access. */
  async seek(
    principal: SchedulerPrincipal,
    consumerId: string,
    offset: number,
  ): Promise<RetrievalScheduleStatus> {
    if (this.closed) return this.status('stopped');
    if (!Number.isSafeInteger(offset) || offset < 0)
      throw new RangeError('Invalid seek byte offset');
    this.expire();
    const interest = this.interests.get(key(principal, consumerId));
    if (
      !this.policy(principal) ||
      !interest ||
      !['playback', 'early_play'].includes(interest.intent)
    )
      return this.status('not_allowed');
    interest.seekOffset = offset;
    await this.tick();
    return this.observe(principal, consumerId) ?? this.status('stopped');
  }

  /** Explicit retry bypasses a failure backoff once, only for an authorized owner of the interest. */
  async retry(principal: SchedulerPrincipal, consumerId: string): Promise<RetrievalScheduleStatus> {
    this.expire();
    const interest = this.interests.get(key(principal, consumerId));
    if (!this.policy(principal) || !interest) return this.status('not_allowed');
    const job = this.job(interest.targetId);
    // Without a failure there is nothing to retry; half the current backoff bounds source attempts.
    if (job.observation?.failure && this.time() >= job.failedAtMs + backoffMs(job.failures) / 2)
      job.retryAtMs = 0;
    await this.tick();
    return this.observe(principal, consumerId) ?? this.status('stopped');
  }

  /** Consumer-local observations reveal neither queue positions nor another account's work. */
  observe(principal: SchedulerPrincipal, consumerId: string): RetrievalScheduleStatus | undefined {
    this.expire();
    if (this.closed) return this.status('stopped');
    const interest = this.interests.get(key(principal, consumerId));
    if (!interest) return undefined;
    if (!this.policy(principal)) return this.status('not_allowed');
    const job = this.jobs.get(interest.targetId);
    if (!job) return this.status('queued');
    if (this.satisfied(interest)) return this.status('buffered');
    if (job.unconfirmed) return this.status('unavailable', null, this.time() + 1000);
    if (job.observation?.failure)
      return this.status(
        job.observation.failure === 'vpn' ? 'vpn_unavailable' : 'source_unavailable',
        'retrying',
        job.retryAtMs,
      );
    const reason = this.queued.get(interest.key);
    if (reason) return this.status('queued', reason, reason === 'retrying' ? job.retryAtMs : null);
    return this.status(job.mayRun ? 'retrieving' : 'queued');
  }

  /** Trusted owner configuration only; the next cycle reduces existing grants first. */
  configure(value: SchedulerSettings): void {
    this.configuration = settings(value);
  }

  /** Account/profile removal hooks can withdraw queued and active demand without deleting bytes. */
  async revokeAccount(accountId: string): Promise<void> {
    identity(accountId);
    for (const [id, interest] of this.interests)
      if (interest.accountId === accountId) this.interests.delete(id);
    if (!this.closed) await this.tick();
  }

  tick(): Promise<TickState> {
    return this.closed ? Promise.resolve('stopped') : this.run(false);
  }

  /** False keeps shutdown unconfirmed; no file/transfer resource may be assumed released. */
  async stop(): Promise<boolean> {
    this.closed = true;
    this.abort.abort();
    const pending = this.active;
    if (pending) {
      try {
        await untilAborted(
          // log: n/a — an aborted cycle rejecting is the expected end; only the timeout is reported.
          pending.catch(() => undefined),
          AbortSignal.timeout(this.timeoutMs),
        );
      } catch {
        this.logger.warn(
          { event: 'retrieval.scheduler.stop_unconfirmed' },
          'Retrieval scheduler stop timed out',
        );
        if (this.active === pending) return false;
      }
    }
    return (
      (await this.run(true)) === 'applied' && [...this.jobs.values()].every((job) => !job.mayRun)
    );
  }

  private async run(stopping: boolean): Promise<TickState> {
    if (this.active) return 'busy';
    const signal = stopping
      ? AbortSignal.timeout(this.timeoutMs)
      : AbortSignal.any([this.abort.signal, AbortSignal.timeout(this.cycleTimeoutMs)]);
    const operation = this.cycle(signal, stopping).finally(() => {
      this.active = undefined;
    });
    this.active = operation;
    try {
      return await untilAborted(operation, signal);
    } catch {
      this.logger.warn(
        { event: 'retrieval.scheduler.cycle_unconfirmed' },
        'Retrieval scheduling could not be confirmed',
      );
      return 'unavailable';
    }
  }

  private async cycle(signal: AbortSignal, stopping: boolean): Promise<TickState> {
    const inventory = await this.engine.inspect(signal, stopping);
    signal.throwIfAborted();
    this.track(inventory);
    // Re-plan after every acknowledged reduction: arrivals, settings and progress can change.
    return this.reconcile(signal, stopping, 3);
  }

  private track(inventory: Awaited<ReturnType<SchedulerEngine['inspect']>>): void {
    if (
      inventory.complete !== true ||
      !Array.isArray(inventory.jobs) ||
      inventory.jobs.length > MAX_INVENTORY
    )
      throw new Error('Incomplete owned transfer inventory');
    const snapshots = new Map<string, SchedulerObservation>();
    for (const raw of inventory.jobs) {
      const observed = observation(raw);
      if (snapshots.has(observed.targetId)) throw new Error('Duplicate owned transfer identity');
      snapshots.set(observed.targetId, observed);
    }
    for (const job of this.jobs.values())
      if (!snapshots.has(job.targetId)) {
        job.observation = undefined;
        job.mayRun = false;
        job.unconfirmed = false;
        job.rate = 0;
        job.signature = undefined;
        job.lastControlRunning = false;
      }
    for (const observed of snapshots.values()) {
      // Untracked paused transfers need nothing; a running one is tracked even past MAX_JOBS so
      // that it is paused, then forgettable under pressure.
      if (!this.jobs.has(observed.targetId) && !observed.running) continue;
      this.record(this.job(observed.targetId), observed, false);
    }
    this.prune();
  }

  /** Confirms every reduction before any grant; at most `rounds` re-plans per cycle. */
  private async reconcile(
    signal: AbortSignal,
    stopping: boolean,
    rounds: number,
  ): Promise<TickState> {
    if (rounds === 0) return 'busy';
    signal.throwIfAborted();
    const plan = this.plan(stopping);
    this.queued = new Map(plan.queued);
    const reductions = this.reductions(plan);
    if (reductions.length)
      return (await this.apply(reductions, signal))
        ? this.reconcile(signal, stopping, rounds - 1)
        : 'unavailable';
    const commands = plan.selected
      .map((entry) => this.control(this.job(entry.targetId), entry))
      .filter((entry) => {
        const job = this.job(entry.targetId);
        return !job.mayRun || job.signature !== this.signature(entry);
      });
    if (commands.length && !(await this.apply(commands, signal))) return 'unavailable';
    signal.throwIfAborted();
    // A start the engine refused re-plans first: renewal covers confirmed running grants only.
    if (plan.selected.some((entry) => !this.job(entry.targetId).mayRun))
      return this.reconcile(signal, stopping, rounds - 1);
    if (this.engine.renew) {
      const stable = Object.freeze(
        plan.selected.map((entry) => this.control(this.job(entry.targetId), entry)),
      );
      if (!(await this.engine.renew(stable, signal))) return 'unavailable';
    }
    return 'applied';
  }

  private reductions(plan: SchedulingPlan): SchedulerControl[] {
    const grants = new Map(plan.selected.map((entry) => [entry.targetId, entry]));
    const reductions: SchedulerControl[] = [];
    for (const job of this.jobs.values()) {
      const grant = grants.get(job.targetId);
      const control = this.control(job, grant);
      if (
        (job.mayRun &&
          (!grant || job.rate === 0 || job.rate > grant.downloadLimitBytesPerSecond)) ||
        (!grant && this.owesStop(job, control))
      )
        reductions.push(control);
    }
    return reductions;
  }

  private plan(stopping: boolean): SchedulingPlan {
    this.expire();
    const candidates: SchedulingCandidate[] = [];
    if (!stopping)
      for (const interest of this.interests.values()) {
        const policy = this.policy(interest);
        if (!policy) continue;
        candidates.push({
          ...interest,
          household: policy.group === 'household',
          activeLimit:
            policy.activeLimit ??
            (policy.group === 'household'
              ? this.configuration.householdLimit
              : this.configuration.guestLimit),
          retryAtMs: this.job(interest.targetId).retryAtMs,
        });
      }
    return planRetrievals(
      candidates,
      new Map([...this.jobs.values()].map((job) => [job.targetId, job.observation ?? EMPTY])),
      this.configuration,
      this.time(),
    );
  }

  private control(job: Job, grant: ScheduledSelection | undefined): SchedulerControl {
    return Object.freeze({
      targetId: job.targetId,
      token: randomUUID(),
      running: grant !== undefined,
      intent: grant?.intent ?? 'prefetch',
      goal: grant?.goal ?? 'start_buffer',
      downloadLimitBytesPerSecond: grant?.downloadLimitBytesPerSecond ?? 0,
      seekOffsets: Object.freeze([...(grant?.seekOffsets ?? [])]),
      lastSheetOpenedAt: job.lastSheetOpenedAt,
    });
  }

  /** True while an observed job still owes the engine a stop carrying its latest state. */
  private owesStop(job: Job, stop: SchedulerControl = this.control(job, undefined)): boolean {
    return (
      job.observation !== undefined &&
      job.signature !== this.signature(stop) &&
      (job.lastSheetOpenedAt !== null || job.lastControlRunning)
    );
  }

  private signature(control: SchedulerControl): string {
    return JSON.stringify([
      control.running,
      control.intent,
      control.goal,
      control.downloadLimitBytesPerSecond,
      control.seekOffsets,
      control.lastSheetOpenedAt,
    ]);
  }

  private async apply(
    controls: readonly SchedulerControl[],
    signal: AbortSignal,
  ): Promise<boolean> {
    // An unknown reply must retain a possible running job at its conservative previous cap.
    for (const control of controls) {
      const job = this.job(control.targetId);
      job.unconfirmed = true;
      if (!control.running) continue;
      job.rate =
        job.mayRun && job.rate === 0 ? 0 : Math.max(job.rate, control.downloadLimitBytesPerSecond);
      job.mayRun = true;
    }
    const replies = await this.engine.apply(Object.freeze([...controls]), signal);
    signal.throwIfAborted();
    const checked = checkedReplies(controls, replies);
    if (!checked) return false;
    for (const { control, observed } of checked) {
      const job = this.job(control.targetId);
      this.record(job, observed, control.running);
      job.signature = this.signature(control);
      job.lastControlRunning = control.running;
    }
    return true;
  }

  private record(job: Job, observed: SchedulerObservation, attempted: boolean): void {
    const previousFailure = job.observation?.failure;
    job.observation = observed;
    job.unconfirmed = false;
    job.mayRun = observed.running;
    job.rate = observed.downloadLimitBytesPerSecond;
    if (observed.failure === null) {
      job.failures = 0;
      job.retryAtMs = 0;
    } else if (!previousFailure || attempted) {
      job.failures = Math.min(job.failures + 1, 6);
      job.failedAtMs = this.time();
      job.retryAtMs = job.failedAtMs + backoffMs(job.failures);
    }
  }

  private policy(principal: SchedulerPrincipal): RetrievalAccountPolicy | undefined {
    try {
      const policy = this.authorize(
        Object.freeze({ accountId: principal.accountId, profileId: principal.profileId }),
      );
      if (
        policy?.adult !== true ||
        !['household', 'guest'].includes(policy.group) ||
        (policy.activeLimit !== undefined &&
          (!Number.isInteger(policy.activeLimit) ||
            policy.activeLimit < 1 ||
            policy.activeLimit > 32))
      )
        return undefined;
      return { ...policy };
    } catch {
      this.logger.warn(
        { event: 'retrieval.scheduler.policy_unavailable' },
        'Retrieval account policy unavailable',
      );
      return undefined;
    }
  }

  private job(targetId: string): Job {
    let job = this.jobs.get(targetId);
    if (!job) {
      job = {
        targetId,
        observation: undefined,
        mayRun: false,
        unconfirmed: false,
        rate: 0,
        lastSheetOpenedAt: null,
        signature: undefined,
        lastControlRunning: false,
        failures: 0,
        retryAtMs: 0,
        failedAtMs: 0,
        touchedAt: this.time(),
      };
      this.jobs.set(targetId, job);
    }
    return job;
  }

  private satisfied(interest: Interest): boolean {
    return retrievalGoalSatisfied(
      interest.intent,
      this.jobs.get(interest.targetId)?.observation,
      interest.seekOffset,
    );
  }

  private prune(): void {
    if (this.jobs.size < MAX_JOBS && this.interests.size < MAX_CONSUMERS) return;
    const demands = new Map<string, Interest[]>();
    for (const interest of this.interests.values()) {
      const list = demands.get(interest.targetId);
      if (list) list.push(interest);
      else demands.set(interest.targetId, [interest]);
    }
    const demanded = new Set(demands.keys());
    const complete = [...this.jobs.values()]
      .filter(
        (job) =>
          // Forgettable once its demand is met and it owes the engine nothing: not running, no
          // control in flight, no pause after a running control, no unsent sheet timestamp.
          !job.mayRun &&
          !job.unconfirmed &&
          !job.lastControlRunning &&
          !this.owesStop(job) &&
          (demands.get(job.targetId) ?? []).every((interest) => this.satisfied(interest)),
      )
      // Jobs without consumers go first, so satisfied consumer state is kept longest.
      .sort(
        (a, b) =>
          Number(demanded.has(a.targetId)) - Number(demanded.has(b.targetId)) ||
          a.touchedAt - b.touchedAt,
      );
    while (
      (this.jobs.size >= MAX_JOBS || this.interests.size >= MAX_CONSUMERS) &&
      complete.length
    ) {
      const job = complete.shift();
      if (!job) break;
      for (const [id, interest] of this.interests)
        if (interest.targetId === job.targetId) this.interests.delete(id);
      this.jobs.delete(job.targetId);
    }
  }

  private expire(): void {
    const at = this.time();
    for (const [id, interest] of this.interests)
      if (interest.expiresAtMs !== null && interest.expiresAtMs <= at) this.interests.delete(id);
  }

  private time(): number {
    const value = this.now();
    if (!Number.isSafeInteger(value) || value < 0 || value > Number.MAX_SAFE_INTEGER - 60_000)
      throw new RangeError('Invalid scheduler clock');
    return value;
  }

  private status(
    state: RetrievalScheduleStatus['state'],
    reason: QueueReason | null = null,
    retryAtMs: number | null = null,
  ): RetrievalScheduleStatus {
    return { state, reason, retryAtMs };
  }
}

/** One engine acknowledgement. */
type EngineReply = Awaited<ReturnType<SchedulerEngine['apply']>>[number];

/** Every control answered once, by its own target, within its grant; else undefined. */
function checkedReplies(
  controls: readonly SchedulerControl[],
  replies: readonly EngineReply[],
): Array<{ control: SchedulerControl; observed: SchedulerObservation }> | undefined {
  if (replies.length !== controls.length) return undefined;
  const byToken = new Map(replies.map((reply) => [reply.token, reply]));
  if (byToken.size !== replies.length) return undefined;
  const checked: Array<{ control: SchedulerControl; observed: SchedulerObservation }> = [];
  for (const control of controls) {
    const reply = byToken.get(control.token);
    if (reply?.observation.targetId !== control.targetId) return undefined;
    const observed = observation(reply.observation);
    if (!withinGrant(control, observed)) return undefined;
    checked.push({ control, observed });
  }
  return checked;
}

function withinGrant(control: SchedulerControl, observed: SchedulerObservation): boolean {
  if (observed.running)
    return (
      control.running &&
      observed.downloadLimitBytesPerSecond !== 0 &&
      observed.downloadLimitBytesPerSecond <= control.downloadLimitBytesPerSecond
    );
  return !control.running || observed.failure !== null;
}

/** Bounded exponential backoff: 1 s, doubling, at most 30 s. */
function backoffMs(failures: number): number {
  return Math.min(30_000, 1000 * 2 ** Math.max(0, failures - 1));
}

/** Drives retries and progress at one-second cadence, with an injectable serial timer. */
export function startRetrievalScheduler(
  scheduler: RetrievalScheduler,
  logger: Pick<FastifyBaseLogger, 'warn'>,
  timer: TimerFns = {},
): () => Promise<boolean> {
  const stop = startSerialTimer(
    1 / 60,
    async () => {
      await scheduler.tick();
    },
    () => {
      logger.warn(
        { event: 'retrieval.scheduler.timer_failed' },
        'Retrieval scheduling tick failed',
      );
    },
    timer,
  );
  return async () => {
    await stop();
    return scheduler.stop();
  };
}
