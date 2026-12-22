/** Ordered by descending urgency; display order and source-client state are separate. */
export const RETRIEVAL_PRIORITIES = {
  playback: 5,
  early_play: 4,
  favourite: 3,
  prefetch: 2,
  search: 1,
} as const;

export type RetrievalIntent = keyof typeof RETRIEVAL_PRIORITIES;
export type RetrievalGoal = 'complete' | 'favourite_third' | 'start_buffer' | 'search';
export type QueueReason = 'account_quota' | 'global_quota' | 'bandwidth_unavailable' | 'retrying';

/** Local verified progress supplied by the cache adapter, never upstream completion hints. */
export interface ScheduledProgress {
  readonly complete: boolean;
  readonly startBufferFull: boolean;
  readonly favouriteThirdFull: boolean;
  readonly searchComplete: boolean;
  /** Configured startup windows verified from each requested byte offset. */
  readonly readySeekOffsets: readonly number[];
}

/** One server-authorized consumer; account limits count targets, not tabs or profiles. */
export interface SchedulingCandidate {
  readonly key: string;
  readonly targetId: string;
  readonly accountId: string;
  readonly household: boolean;
  readonly activeLimit: number;
  readonly intent: RetrievalIntent;
  readonly sequence: number;
  readonly seekOffset: number | null;
  readonly retryAtMs: number;
}

export interface ScheduledSelection {
  readonly targetId: string;
  readonly intent: RetrievalIntent;
  readonly goal: RetrievalGoal;
  readonly consumers: readonly string[];
  readonly seekOffsets: readonly number[];
  readonly downloadLimitBytesPerSecond: number;
}

export interface SchedulingPlan {
  readonly selected: readonly ScheduledSelection[];
  readonly queued: ReadonlyMap<string, QueueReason>;
  readonly budgetBytesPerSecond: number;
}

export interface SchedulingLimits {
  /** Zero means unknown/unavailable, never unlimited. */
  readonly linkBytesPerSecond: number;
  readonly bandwidthPercent: number;
  readonly maxConcurrent: number;
}

const GOALS: Record<RetrievalIntent, RetrievalGoal> = {
  playback: 'complete',
  early_play: 'start_buffer',
  favourite: 'favourite_third',
  prefetch: 'start_buffer',
  search: 'search',
};
const GOAL_ORDER: Record<RetrievalGoal, number> = {
  complete: 4,
  favourite_third: 3,
  start_buffer: 2,
  search: 1,
};

/** Completeness is an observation for scheduling, not authorization for a media read. */
export function retrievalGoalSatisfied(
  intent: RetrievalIntent,
  progress: ScheduledProgress | undefined,
  seekOffset: number | null,
): boolean {
  if (!progress) return false;
  if (progress.complete) return true;
  if (seekOffset !== null && !progress.readySeekOffsets.includes(seekOffset)) return false;
  switch (GOALS[intent]) {
    case 'complete':
      return false;
    case 'favourite_third':
      return progress.favouriteThirdFull;
    case 'start_buffer':
      return seekOffset !== null || progress.startBufferFull;
    case 'search':
      return progress.searchComplete;
  }
}

/** Validate operator configuration before it replaces an earlier working configuration. */
export function validateSchedulingLimits(limits: SchedulingLimits): void {
  if (
    !Number.isSafeInteger(limits.linkBytesPerSecond) ||
    limits.linkBytesPerSecond < 0 ||
    !Number.isInteger(limits.bandwidthPercent) ||
    limits.bandwidthPercent < 1 ||
    limits.bandwidthPercent > 100 ||
    !Number.isInteger(limits.maxConcurrent) ||
    limits.maxConcurrent < 1 ||
    limits.maxConcurrent > 32
  )
    throw new RangeError('Invalid retrieval scheduling limits');
}

interface SelectedTarget {
  targetId: string;
  intent: RetrievalIntent;
  goal: RetrievalGoal;
  consumers: string[];
  seekOffsets: Set<number>;
}

function validCandidate(candidate: SchedulingCandidate): boolean {
  return (
    !!candidate.key &&
    !!candidate.accountId &&
    !!candidate.targetId &&
    Object.hasOwn(RETRIEVAL_PRIORITIES, candidate.intent) &&
    typeof candidate.household === 'boolean' &&
    Number.isInteger(candidate.activeLimit) &&
    candidate.activeLimit >= 1 &&
    candidate.activeLimit <= 32 &&
    Number.isSafeInteger(candidate.sequence) &&
    candidate.sequence >= 0 &&
    Number.isSafeInteger(candidate.retryAtMs) &&
    candidate.retryAtMs >= 0 &&
    (candidate.seekOffset === null ||
      (Number.isSafeInteger(candidate.seekOffset) && candidate.seekOffset >= 0))
  );
}

/** Validates every candidate and returns the strictest active limit of each account. */
function accountLimits(candidates: readonly SchedulingCandidate[]): Map<string, number> {
  const limits = new Map<string, number>();
  const keys = new Set<string>();
  for (const candidate of candidates) {
    if (keys.has(candidate.key) || !validCandidate(candidate))
      throw new RangeError('Invalid scheduling candidate');
    keys.add(candidate.key);
    limits.set(
      candidate.accountId,
      Math.min(limits.get(candidate.accountId) ?? 32, candidate.activeLimit),
    );
  }
  return limits;
}

function join(selected: Map<string, SelectedTarget>, candidate: SchedulingCandidate): void {
  const goal = GOALS[candidate.intent];
  const target = selected.get(candidate.targetId) ?? {
    targetId: candidate.targetId,
    intent: candidate.intent,
    goal,
    consumers: [],
    seekOffsets: new Set<number>(),
  };
  selected.set(candidate.targetId, target);
  if (GOAL_ORDER[goal] > GOAL_ORDER[target.goal]) target.goal = goal;
  target.consumers.push(candidate.key);
  if (candidate.seekOffset !== null) target.seekOffsets.add(candidate.seekOffset);
}

/** Why a pending candidate cannot start now, or null when it can join a transfer. */
function queueReason(
  candidate: SchedulingCandidate,
  accountTargets: ReadonlySet<string>,
  context: {
    readonly now: number;
    readonly budget: number;
    readonly accountLimit: number;
    readonly selected: ReadonlyMap<string, SelectedTarget>;
    readonly maxTargets: number;
  },
): QueueReason | null {
  if (candidate.retryAtMs > context.now) return 'retrying';
  if (context.budget === 0) return 'bandwidth_unavailable';
  if (!accountTargets.has(candidate.targetId) && accountTargets.size >= context.accountLimit)
    return 'account_quota';
  if (!context.selected.has(candidate.targetId) && context.selected.size >= context.maxTargets)
    return 'global_quota';
  return null;
}

/**
 * Pure greedy priority policy. Repeated consumers share one transfer and one account slot.
 * Every run grant is positive: downstream clients often interpret a zero rate as unlimited.
 * Higher priority can displace a prefetch, but the coordinator must confirm stops/reductions
 * before acting on the new grants. Queued work is retained rather than silently discarded.
 */
export function planRetrievals(
  candidates: readonly SchedulingCandidate[],
  progress: ReadonlyMap<string, ScheduledProgress>,
  limits: SchedulingLimits,
  now: number,
): SchedulingPlan {
  validateSchedulingLimits(limits);
  if (!Number.isSafeInteger(now) || now < 0) throw new RangeError('Invalid scheduling time');
  const budget = Number(
    (BigInt(limits.linkBytesPerSecond) * BigInt(limits.bandwidthPercent)) / 100n,
  );
  const limitsByAccount = accountLimits(candidates);
  const maxTargets = Math.min(limits.maxConcurrent, budget);
  const queued = new Map<string, QueueReason>();
  const selected = new Map<string, SelectedTarget>();
  const charged = new Map<string, Set<string>>();
  const ordered = [...candidates].sort(
    (a, b) =>
      RETRIEVAL_PRIORITIES[b.intent] - RETRIEVAL_PRIORITIES[a.intent] ||
      Number(b.household) - Number(a.household) ||
      a.sequence - b.sequence,
  );
  for (const candidate of ordered) {
    const done = retrievalGoalSatisfied(
      candidate.intent,
      progress.get(candidate.targetId),
      candidate.seekOffset,
    );
    if (done) continue;
    const targets = charged.get(candidate.accountId) ?? new Set<string>();
    const blocked = queueReason(candidate, targets, {
      now,
      budget,
      accountLimit: limitsByAccount.get(candidate.accountId) ?? 0,
      selected,
      maxTargets,
    });
    if (blocked) {
      queued.set(candidate.key, blocked);
      continue;
    }
    join(selected, candidate);
    targets.add(candidate.targetId);
    charged.set(candidate.accountId, targets);
  }
  const rate = selected.size ? Math.floor(budget / selected.size) : 0;
  return {
    selected: [...selected.values()].map((target) => ({
      ...target,
      seekOffsets: [...target.seekOffsets],
      downloadLimitBytesPerSecond: rate,
    })),
    queued,
    budgetBytesPerSecond: budget,
  };
}
