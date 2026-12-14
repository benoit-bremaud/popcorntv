import type { FastifyBaseLogger } from 'fastify';
import type { CacheReservation } from './cache-policy.js';
import type {
  CacheEvictionClaim,
  CacheEvictionProof,
  CacheGeneration,
  CacheGenerationRequest,
  CacheObservation,
  CacheRepository,
  CacheReservationResult,
} from './cache-repository.js';
import type { VerifiedPreparationRange } from './verified-ranges.js';

/** Internal transfer identity, never a browser request or an instruction to submit a job. */
export interface CacheTransfer {
  readonly generationId: string;
  readonly attemptId: string;
  readonly backend: string;
  readonly upstreamReference: string;
  readonly sourceId: string;
}

/** Trusted adapter for existing transfers; both operations must honor cancellation. */
export interface CacheTransport {
  observe(transfer: CacheTransfer, signal: AbortSignal): Promise<CacheObservation | undefined>;
  retire(
    transfer: CacheTransfer &
      Pick<CacheGeneration, 'expectedBytes' | 'layoutFingerprint'> & {
        readonly cacheObject: NonNullable<CacheGeneration['cacheObject']>;
      },
    signal: AbortSignal,
  ): Promise<CacheEvictionProof | undefined>;
}

type Unavailable = { readonly state: 'busy' | 'stopped' | 'unavailable' };
type EvictionFailure = { readonly state: 'eviction_unconfirmed' | 'eviction_budget_exhausted' };
type ReservationFailure = Exclude<
  CacheReservationResult,
  { readonly state: 'reserved' | 'already_reserved' | 'evict' }
>;

/** Admission books allocation only; it never makes the file playable. */
export type CacheAdmission =
  | { readonly state: 'admitted'; readonly generation: CacheGeneration }
  | ReservationFailure
  | EvictionFailure
  | Unavailable
  | { readonly state: 'provisioning_refused' | 'reservation_growth_required' };

/** Readiness remains blocked until every retained generation has fresh local hash evidence. */
export type CacheRecovery =
  | { readonly state: 'reconciled'; readonly count: number }
  | { readonly state: 'reconciliation_required'; readonly generationId: string }
  | { readonly state: 'stale_epoch' }
  | EvictionFailure
  | Unavailable;

export type CacheGrowth =
  Exclude<ReturnType<CacheRepository['grow']>, { state: 'evict' }> | EvictionFailure | Unavailable;
export type CacheRefresh =
  | { readonly state: 'reconciled'; readonly ranges: readonly VerifiedPreparationRange[] }
  | { readonly state: 'reconciliation_required' }
  | Unavailable;

function transfer(row: CacheGeneration): CacheTransfer {
  return Object.freeze({
    generationId: row.id,
    attemptId: row.attemptId,
    backend: row.backend,
    upstreamReference: row.upstreamReference,
    sourceId: row.sourceId,
  });
}

/** Waits a bounded time without detaching an outstanding adapter from its occupied slot. */
async function untilAborted<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
  let cancel: () => void = () => undefined;
  const cancelled = new Promise<never>((_resolve, reject) => {
    cancel = () => reject(new Error('cache operation cancelled'));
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
 * Coordinates the durable ledger with a trusted existing-transfer adapter. One asynchronous
 * operation runs at a time; overload is explicit, never an unbounded in-memory queue.
 * Constructing a new coordinator fences the old epoch. No provider submission, network
 * discovery, scheduler, public route or physical-boundary attestation is created here.
 */
export class RetrievalCache {
  private readonly epoch: string;
  private readonly abort = new AbortController();
  private active: Promise<unknown> | undefined;

  constructor(
    private readonly repository: CacheRepository,
    private readonly transport: CacheTransport,
    private readonly logger: Pick<FastifyBaseLogger, 'warn'>,
    private readonly timeoutMs = 10_000,
    private readonly maxEvictions = 16,
  ) {
    if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 60_000)
      throw new RangeError('Invalid cache operation timeout');
    if (!Number.isSafeInteger(maxEvictions) || maxEvictions < 1 || maxEvictions > 256)
      throw new RangeError('Invalid cache eviction budget');
    this.epoch = repository.beginRecovery();
  }

  /** Resumes a durable eviction before rehashing retained owned objects; no path is adopted. */
  recover(signal?: AbortSignal): Promise<CacheRecovery> {
    return this.run<Exclude<CacheRecovery, Unavailable>>(async (bounded) => {
      if (!this.repository.isCurrent(this.epoch)) return { state: 'stale_epoch' };
      const pending = this.repository.resumeEviction(this.epoch);
      if (pending && !(await this.finish(pending, bounded)))
        return { state: 'eviction_unconfirmed' };
      let count = 0;
      for (const row of this.repository.list()) {
        bounded.throwIfAborted();
        if (!row.cacheObject) return { state: 'reconciliation_required', generationId: row.id };
        const observed = await this.observe(row, bounded);
        bounded.throwIfAborted();
        if (!observed || !(await this.repository.reconcile(this.epoch, observed, bounded)))
          return { state: 'reconciliation_required', generationId: row.id };
        count += 1;
      }
      return this.repository.isCurrent(this.epoch)
        ? { state: 'reconciled', count }
        : { state: 'stale_epoch' };
    }, signal);
  }

  /** Stops exact idle transfers before deleting bytes, remeasuring after every eviction. */
  admit(
    request: CacheGenerationRequest,
    kind: CacheReservation['kind'] = 'prefetch',
    signal?: AbortSignal,
  ): Promise<CacheAdmission> {
    const snapshot = Object.freeze({ ...request });
    return this.run<Exclude<CacheAdmission, Unavailable>>(async (bounded) => {
      for (let remaining = this.maxEvictions; remaining >= 0; remaining -= 1) {
        bounded.throwIfAborted();
        const result = this.repository.reserve(this.epoch, snapshot, kind);
        if (result.state === 'evict') {
          if (remaining === 0) return { state: 'eviction_budget_exhausted' };
          const claim = this.repository.claimEviction(this.epoch, result.entryId, {
            entryId: `pending:${snapshot.attemptId}`,
            bytes: snapshot.reservedBytes,
            kind,
            priority: snapshot.priority,
          });
          if (!claim || !(await this.finish(claim, bounded)))
            return { state: 'eviction_unconfirmed' };
          continue;
        }
        if (!('generation' in result)) return result;
        if (result.generation.reservedBytes < snapshot.reservedBytes)
          return { state: 'reservation_growth_required' };
        if (
          !result.generation.cacheObject &&
          !this.repository.provision(this.epoch, result.generation.id)
        )
          return { state: 'provisioning_refused' };
        const current = this.repository.list().find((row) => row.id === result.generation.id);
        if (!current || current.reconciledEpoch !== this.epoch)
          return { state: 'reconciliation_required' };
        return { state: 'admitted', generation: current };
      }
      return { state: 'eviction_budget_exhausted' };
    }, signal);
  }

  /** Grows an existing promise through the same bounded pressure/terminal-proof protocol. */
  grow(
    generationId: string,
    targetBytes: number,
    kind: CacheReservation['kind'],
    signal?: AbortSignal,
  ): Promise<CacheGrowth> {
    return this.run<Exclude<CacheGrowth, Unavailable>>(async (bounded) => {
      for (let remaining = this.maxEvictions; remaining >= 0; remaining -= 1) {
        bounded.throwIfAborted();
        const row = this.repository.list().find((candidate) => candidate.id === generationId);
        if (!row) return { state: 'unconfirmed_attempt' as const };
        const result = this.repository.grow(this.epoch, generationId, targetBytes, kind);
        if (result.state !== 'evict') return result;
        if (remaining === 0) return { state: 'eviction_budget_exhausted' as const };
        const claim = this.repository.claimEviction(this.epoch, result.entryId, {
          entryId: generationId,
          bytes: targetBytes - row.reservedBytes,
          kind,
          priority: row.priority,
        });
        if (!claim || !(await this.finish(claim, bounded)))
          return { state: 'eviction_unconfirmed' as const };
      }
      return { state: 'eviction_budget_exhausted' as const };
    }, signal);
  }

  /** Refreshes local verified ranges without turning provider completion hints into permission. */
  refresh(generationId: string, signal?: AbortSignal): Promise<CacheRefresh> {
    return this.run<Exclude<CacheRefresh, Unavailable>>(async (bounded) => {
      const row = this.repository.list().find((candidate) => candidate.id === generationId);
      if (!row) return { state: 'reconciliation_required' };
      const observed = await this.observe(row, bounded);
      bounded.throwIfAborted();
      const ranges = observed
        ? await this.repository.reconcile(this.epoch, observed, bounded)
        : undefined;
      return ranges ? { state: 'reconciled', ranges } : { state: 'reconciliation_required' };
    }, signal);
  }

  /** Read-only fence for held readers; stopping/recovery invalidates future emitted bytes. */
  isCurrent(): boolean {
    return !this.abort.signal.aborted && this.repository.isCurrent(this.epoch);
  }

  /** Operation pins protect allocation without recording playback; no pin grants byte access. */
  pin(generationId: string, usage: 'playback' | 'operation' = 'playback'): string | undefined {
    return this.abort.signal.aborted
      ? undefined
      : this.repository.pin(this.epoch, generationId, usage === 'playback');
  }

  /** Survives local commands, cancellation and stop; only terminal eviction can clear it. */
  retainWriter(generationId: string): boolean {
    return !this.abort.signal.aborted && this.repository.retainWriter(this.epoch, generationId);
  }

  /** Old exact pins may be released after stop or epoch fencing. */
  unpin(generationId: string, token: string): boolean {
    return this.repository.unpin(generationId, token);
  }

  touch(generationId: string, priority: number, favourite: boolean): boolean {
    return (
      !this.abort.signal.aborted &&
      this.repository.touch(this.epoch, generationId, priority, favourite)
    );
  }

  /** False means an adapter is still settling: its owned file handles must remain open. */
  async stop(): Promise<boolean> {
    this.abort.abort();
    if (!this.active) return true;
    try {
      await untilAborted(this.active, AbortSignal.timeout(this.timeoutMs));
      return true;
    } catch {
      if (this.active === undefined) return true;
      this.logger.warn({ event: 'retrieval.cache_stop_unconfirmed' }, 'Cache work has not drained');
      return false;
    }
  }

  private async observe(
    row: CacheGeneration,
    signal: AbortSignal,
  ): Promise<CacheObservation | undefined> {
    const binding = transfer(row);
    const observed = await this.transport.observe(binding, signal);
    signal.throwIfAborted();
    if (
      !observed ||
      observed.generationId !== binding.generationId ||
      observed.attemptId !== binding.attemptId ||
      observed.backend !== binding.backend ||
      observed.upstreamReference !== binding.upstreamReference ||
      observed.sourceId !== binding.sourceId
    )
      return undefined;
    return observed;
  }

  private async finish(claim: CacheEvictionClaim, signal: AbortSignal): Promise<boolean> {
    const token = claim.token;
    const { cacheObject, expectedBytes, layoutFingerprint } = claim.generation;
    if (!cacheObject) return false;
    const proof = await this.transport.retire(
      Object.freeze({
        ...transfer(claim.generation),
        expectedBytes,
        layoutFingerprint,
        cacheObject: Object.freeze({ ...cacheObject }),
      }),
      signal,
    );
    signal.throwIfAborted();
    return (
      proof !== undefined && this.repository.finishEviction(this.epoch, token, proof) === 'evicted'
    );
  }

  private async run<T>(
    use: (signal: AbortSignal) => Promise<T>,
    caller?: AbortSignal,
  ): Promise<T | Unavailable> {
    if (this.abort.signal.aborted) return { state: 'stopped' };
    if (this.active) return { state: 'busy' };
    const signal = AbortSignal.any([
      this.abort.signal,
      AbortSignal.timeout(this.timeoutMs),
      ...(caller ? [caller] : []),
    ]);
    if (signal.aborted) return { state: 'unavailable' };
    const operation = use(signal).finally(() => {
      this.active = undefined;
    });
    this.active = operation;
    try {
      return await untilAborted(operation, signal);
    } catch {
      this.logger.warn(
        { event: 'retrieval.cache_operation_unconfirmed' },
        'Cache operation could not be confirmed',
      );
      return { state: 'unavailable' };
    }
  }
}
