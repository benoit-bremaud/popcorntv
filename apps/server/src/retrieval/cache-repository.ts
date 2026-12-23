import { randomUUID } from 'node:crypto';
import { and, eq, sql } from 'drizzle-orm';
import type { FastifyBaseLogger } from 'fastify';
import type { AppDatabase } from '../db/index.js';
import { hasControlChar } from '../library/path-guard.js';
import {
  preparationAttempts as attempts,
  retrievalCacheRuntime as runtime,
  retrievalCacheGenerations as generations,
  retrievalCachePins as pins,
  retrievalCacheWriters as writers,
  retrievalCacheEviction as eviction,
} from '../db/schema.js';
import type { CacheFileIdentity, CacheFiles, CacheSample } from './cache-files.js';
import { decideCacheReservation, DEFAULT_CACHE_LIMIT_BYTES } from './cache-policy.js';
import type { CacheDecision, CacheEntry, CacheKind, CacheReservation } from './cache-policy.js';
import {
  fingerprintPreparationLayout,
  revalidatePreparationRanges,
  MAX_PREPARATION_PIECES,
} from './verified-ranges.js';
import type { PreparationPieceLayout, VerifiedPreparationRange } from './verified-ranges.js';

/** Durable internal record; never sent directly to a browser. */
export type CacheGeneration = typeof generations.$inferSelect;

/** Immutable accepted-transfer binding, independent of the selected client implementation. */
export interface CacheGenerationRequest {
  readonly attemptId: string;
  readonly backend: string;
  readonly upstreamReference: string;
  readonly sourceId: string;
  readonly layoutFingerprint: string;
  readonly expectedBytes: number;
  /** Physical allocation budget, including filesystem rounding/overhead; not logical length. */
  readonly reservedBytes: number;
  readonly priority: number;
}

/** Trusted adapter evidence for exactly one existing generation; this never submits a job. */
export interface CacheObservation {
  readonly generationId: string;
  readonly attemptId: string;
  readonly backend: string;
  readonly upstreamReference: string;
  readonly sourceId: string;
  readonly vpnReady: boolean;
  readonly layout: PreparationPieceLayout;
  readonly completedPieces: readonly number[];
}

/** Trusted terminal-transfer proof, never accepted from a browser or provisional search result. */
export interface CacheEvictionProof {
  readonly generationId: string;
  readonly attemptId: string;
  readonly backend: string;
  readonly upstreamReference: string;
  readonly sourceId: string;
  readonly transferRemoved: true;
  readonly descriptorsClosed: true;
}

/** Durable claim for the one private quarantine slot; an old epoch cannot finalize it. */
export interface CacheEvictionClaim {
  readonly token: string;
  readonly generation: CacheGeneration;
}

/** Allocation proposals are distinct from a provisioned payload or a playback permission. */
export type CacheReservationResult =
  | { readonly state: 'reserved'; readonly generation: CacheGeneration }
  | { readonly state: 'already_reserved'; readonly generation: CacheGeneration }
  | Exclude<CacheDecision, { state: 'reserve' }>
  | {
      readonly state:
        | 'stale_epoch'
        | 'unconfirmed_attempt'
        | 'reconciliation_required'
        | 'identity_conflict'
        | 'eviction_in_progress'
        | 'below_provisioning_allowance';
    };

function natural(value: number): void {
  if (!Number.isSafeInteger(value) || value < 0) throw new RangeError('Invalid cache quantity');
}

function validate(request: CacheGenerationRequest): void {
  natural(request.expectedBytes);
  natural(request.reservedBytes);
  natural(request.priority);
  if (
    request.expectedBytes === 0 ||
    !/^[a-z][a-z0-9-]{0,63}$/.test(request.backend) ||
    !/^[\da-f]{64}$/.test(request.layoutFingerprint) ||
    [request.attemptId, request.upstreamReference, request.sourceId].some(
      (value) =>
        typeof value !== 'string' ||
        value.length < 1 ||
        value.length > 256 ||
        hasControlChar(value),
    )
  )
    throw new RangeError('Invalid cache generation');
}

/**
 * SQLite fences cache mutation across connections and restarts. Source admission, account
 * authorization and write-budget enforcement belong to the trusted coordinator. The file
 * boundary provides real allocation samples while this repository holds the database lock.
 */
export class CacheRepository {
  private readonly operationPins = new Set<string>();
  constructor(
    private readonly db: AppDatabase,
    private readonly files: CacheFiles,
    private readonly now: () => number = Date.now,
    private readonly ownerLimit = DEFAULT_CACHE_LIMIT_BYTES,
    private readonly logger?: Pick<FastifyBaseLogger, 'info' | 'warn'>,
  ) {}

  /** Retained metadata only: neither these ranges nor a reopened record authorize reads. */
  list(): CacheGeneration[] {
    return this.db.select().from(generations).all();
  }

  /** Read-only epoch fence for coordinator readiness, including an empty cache. */
  isCurrent(epoch: string): boolean {
    return this.current(epoch);
  }

  /** Fences every previous coordinator, retaining all byte promises and durable reader pins. */
  beginRecovery(): string {
    return this.db.transaction(
      () => {
        if (this.readonlyPayloads) {
          const rows = this.list();
          if (!rows.length) this.files.sample([]);
          const film = rows[0];
          if (rows.length > 1 || (film?.cacheObject && (this.eviction() || !this.accepted(film))))
            throw new Error('Cannot recover native film identity');
          if (film?.cacheObject) this.assertIdentity(film);
        }
        const epoch = randomUUID();
        this.db
          .insert(runtime)
          .values({ id: 1, epoch })
          .onConflictDoUpdate({ target: runtime.id, set: { epoch } })
          .run();
        this.db
          .update(generations)
          .set({
            // Publish the new epoch and the matching file binding in one transaction.
            reconciledEpoch: this.readonlyPayloads
              ? sql<
                  string | null
                >`case when ${generations.cacheObject} is not null then ${epoch} else null end`
              : null,
            verifiedRanges: [],
            coverageRevision: sql`${generations.coverageRevision} + 1`,
          })
          .run();
        return epoch;
      },
      { behavior: 'immediate' },
    );
  }

  /** Reserves once per accepted attempt; uncertain or conflicting submissions cannot book bytes. */
  reserve(
    epoch: string,
    request: CacheGenerationRequest,
    kind: CacheKind = 'prefetch',
  ): CacheReservationResult {
    validate(request);
    return this.db.transaction(
      () => {
        if (!this.current(epoch)) return { state: 'stale_epoch' };
        if (this.eviction()) return { state: 'eviction_in_progress' };
        if (!this.accepted(request)) return { state: 'unconfirmed_attempt' };
        const rows = this.list();
        const existing = rows.find(
          (row) =>
            row.attemptId === request.attemptId ||
            (row.backend === request.backend &&
              row.upstreamReference === request.upstreamReference),
        );
        if (existing) {
          const same =
            this.sameBinding(existing, request) &&
            existing.expectedBytes === request.expectedBytes &&
            existing.layoutFingerprint === request.layoutFingerprint;
          return same
            ? { state: 'already_reserved', generation: existing }
            : { state: 'identity_conflict' };
        }
        if (this.readonlyPayloads && rows.length) return { state: 'identity_conflict' };
        if (rows.some((row) => row.reconciledEpoch !== epoch))
          return { state: 'reconciliation_required' };
        // A promise that provision() must refuse would never get bytes, nor ever be released.
        if (request.reservedBytes < this.files.provisioningAllowanceBytes)
          return { state: 'below_provisioning_allowance' };
        const id = randomUUID();
        const now = this.time();
        const decision = this.decide(
          rows,
          { entryId: id, bytes: request.reservedBytes, kind, priority: request.priority },
          now,
        );
        if (decision.state !== 'reserve') return decision;
        const generation = this.db
          .insert(generations)
          .values({ id, ...request, lastOpenedAt: now, reconciledEpoch: epoch })
          .returning()
          .get();
        if (!generation) throw new Error('Cache reservation missing after insertion');
        return { state: 'reserved', generation };
      },
      { behavior: 'immediate' },
    );
  }

  /** Absolute target makes retries idempotent. Shrinking promises belongs to verified release. */
  grow(
    epoch: string,
    id: string,
    targetBytes: number,
    kind: CacheKind,
  ):
    | CacheDecision
    | {
        readonly state:
          | 'stale_epoch'
          | 'reconciliation_required'
          | 'unconfirmed_attempt'
          | 'eviction_in_progress';
      } {
    natural(targetBytes);
    return this.db.transaction(
      () => {
        if (!this.current(epoch)) return { state: 'stale_epoch' };
        if (this.eviction()) return { state: 'eviction_in_progress' };
        const rows = this.list();
        const row = rows.find((candidate) => candidate.id === id);
        if (!row || !this.accepted(row)) return { state: 'unconfirmed_attempt' };
        if (rows.some((candidate) => candidate.reconciledEpoch !== epoch))
          return { state: 'reconciliation_required' };
        if (targetBytes < row.reservedBytes)
          throw new RangeError('Cache growth cannot shrink a reservation');
        const decision = this.decide(rows, {
          entryId: id,
          bytes: targetBytes - row.reservedBytes,
          kind,
          priority: row.priority,
          totalBytes: targetBytes,
        });
        if (decision.state === 'reserve')
          this.db
            .update(generations)
            .set({ reservedBytes: targetBytes })
            .where(eq(generations.id, id))
            .run();
        return decision;
      },
      { behavior: 'immediate' },
    );
  }

  get readonlyPayloads(): boolean {
    return this.files.readonlyPayloads;
  }

  private canProvision(epoch: string, row: CacheGeneration | undefined): row is CacheGeneration {
    if (!this.current(epoch) || this.eviction() || !row || !this.accepted(row) || row.cacheObject)
      return false;
    // The deployment-qualified allowance covers shared-root metadata growth.
    const allowance = this.files.provisioningAllowanceBytes;
    natural(allowance);
    return (
      row.reservedBytes >= allowance &&
      this.hasHeadroom(row, allowance, this.readonlyPayloads ? row.id : undefined)
    );
  }

  private hasHeadroom(row: CacheGeneration, bytes: number, creatingId?: string): boolean {
    return (
      this.decide(
        this.list(),
        {
          entryId: row.id,
          bytes,
          kind: 'prefetch',
          priority: row.priority,
        },
        this.time(),
        creatingId,
      ).state === 'reserve'
    );
  }

  /**
   * Throws unless the bound file is still the exact one. No free space is asked for: the bytes are
   * already reserved, and an existing writer must stay stoppable. The film may also start again,
   * because the engine checks its own quota before every start.
   */
  private assertIdentity(row: CacheGeneration): void {
    this.files.sample([row]);
  }

  /** Native pins require a current epoch. Restore identity only, never previous byte permissions. */
  requalify(epoch: string, id: string): CacheGeneration | undefined {
    return this.db.transaction(
      () => {
        const row = this.get(id);
        if (
          !this.readonlyPayloads ||
          !this.current(epoch) ||
          this.eviction() ||
          !row?.cacheObject ||
          !this.accepted(row)
        )
          return undefined;
        this.assertIdentity(row);
        this.db
          .update(generations)
          .set({
            reconciledEpoch: epoch,
            verifiedRanges: [],
            coverageRevision: row.coverageRevision + 1,
          })
          .where(eq(generations.id, id))
          .run();
        return this.get(id);
      },
      { behavior: 'immediate' },
    );
  }

  /** The reservation itself is the durable attempt/generation key, including after a lost reply. */
  beginCreate(epoch: string, id: string): boolean {
    if (!this.readonlyPayloads) return false;
    return this.db.transaction(() => this.canProvision(epoch, this.get(id)), {
      behavior: 'immediate',
    });
  }

  /** Recheck a writer receipt through the server mount before binding the empty file. */
  completeCreate(
    epoch: string,
    id: string,
    identity: Pick<CacheFileIdentity, 'device' | 'directoryInode' | 'inode'>,
  ): boolean {
    if (!this.readonlyPayloads) return false;
    return this.db.transaction(
      () => {
        const row = this.get(id);
        if (
          !this.current(epoch) ||
          this.eviction() ||
          !row ||
          row.cacheObject ||
          !this.accepted(row)
        )
          return false;
        let cacheObject: CacheFileIdentity;
        try {
          cacheObject = this.files.verifyCreated(id, identity);
        } catch {
          // log: n/a — a file that does not match is refused; the caller reports the failed creation.
          return false;
        }
        return this.bindCreated(epoch, row, cacheObject);
      },
      { behavior: 'immediate' },
    );
  }

  /** Exclusive local creation. Interrupted orphans are never adopted by name. */
  provision(epoch: string, id: string): boolean {
    if (this.readonlyPayloads) return false;
    return this.db.transaction(
      () => {
        const row = this.get(id);
        if (!this.canProvision(epoch, row)) return false;
        return this.bindCreated(epoch, row, this.files.create(id));
      },
      { behavior: 'immediate' },
    );
  }

  private bindCreated(
    epoch: string,
    row: CacheGeneration,
    cacheObject: CacheFileIdentity,
  ): boolean {
    this.db
      .update(generations)
      .set({ cacheObject, coverageRevision: row.coverageRevision + 1 })
      .where(eq(generations.id, row.id))
      .run();
    let ready = false;
    try {
      ready = this.hasHeadroom(row, 0);
    } catch (error) {
      // A writer may have committed the file already. Keep its verified identity and block pins.
      if (!this.readonlyPayloads) throw error;
    }
    if (!ready || this.readonlyPayloads)
      this.db
        .update(generations)
        .set({ reconciledEpoch: ready ? epoch : null, verifiedRanges: [] })
        .where(eq(generations.id, row.id))
        .run();
    return ready;
  }

  /**
   * Hashes hinted pieces not yet verified in this epoch, at most `budgetBytes` of them
   * (unbounded by default), and rejects stale epochs/revisions after asynchronous IO.
   */
  async reconcile(
    epoch: string,
    observation: CacheObservation,
    signal?: AbortSignal,
    budgetBytes = Number.POSITIVE_INFINITY,
  ): Promise<VerifiedPreparationRange[] | undefined> {
    signal?.throwIfAborted();
    // Both fingerprinting and hashing use this bounded snapshot, never caller-owned arrays.
    fingerprintPreparationLayout(observation.layout);
    if (observation.completedPieces.length > MAX_PREPARATION_PIECES)
      throw new RangeError('Too many cache piece hints');
    const layout = {
      fileSize: observation.layout.fileSize,
      pieceSize: observation.layout.pieceSize,
      ...(observation.layout.tailPaddingBytes
        ? { tailPaddingBytes: observation.layout.tailPaddingBytes }
        : {}),
      pieceHashes: [...observation.layout.pieceHashes],
    };
    const completedPieces = [...observation.completedPieces];
    const row = this.get(observation.generationId);
    if (
      !this.current(epoch) ||
      this.eviction()?.generationId === observation.generationId ||
      !row?.cacheObject ||
      observation.vpnReady !== true ||
      !this.sameBinding(row, observation) ||
      !this.accepted(row) ||
      row.expectedBytes !== layout.fileSize ||
      row.layoutFingerprint !== fingerprintPreparationLayout(layout)
    )
      return undefined;
    const ranges = await this.files.read(row.id, row.cacheObject, (file) =>
      revalidatePreparationRanges(file, layout, completedPieces, signal, {
        verified: row.reconciledEpoch === epoch ? row.verifiedRanges : [],
        budgetBytes,
      }),
    );
    signal?.throwIfAborted();
    return this.db.transaction(
      () => {
        const current = this.get(row.id);
        if (
          !this.current(epoch) ||
          this.eviction()?.generationId === row.id ||
          current?.coverageRevision !== row.coverageRevision ||
          current.expectedBytes !== row.expectedBytes ||
          current.layoutFingerprint !== row.layoutFingerprint ||
          !this.sameBinding(current, row) ||
          !this.accepted(current)
        )
          return undefined;
        this.db
          .update(generations)
          .set({
            verifiedRanges: ranges,
            reconciledEpoch: epoch,
            coverageRevision: row.coverageRevision + 1,
          })
          .where(eq(generations.id, row.id))
          .run();
        return ranges;
      },
      { behavior: 'immediate' },
    );
  }

  /**
   * Drops a promise from an earlier epoch that never got an owned object: no bytes exist to
   * delete, so recovery can release it instead of blocking every later admission.
   */
  release(epoch: string, id: string): boolean {
    if (this.readonlyPayloads) return false;
    return this.db.transaction(
      () => {
        const row = this.get(id);
        if (
          !this.current(epoch) ||
          !row ||
          row.cacheObject ||
          row.reconciledEpoch === epoch ||
          this.eviction()?.generationId === id ||
          this.db.select().from(pins).where(eq(pins.generationId, id)).get()
        )
          return false;
        return this.db.delete(generations).where(eq(generations.id, id)).run().changes === 1;
      },
      { behavior: 'immediate' },
    );
  }

  /** Protects a confirmed generation, without claiming that its bytes are playable. */
  pin(epoch: string, id: string, recordPlayback = true): string | undefined {
    return this.db.transaction(
      () => {
        const row = this.get(id);
        if (
          !this.current(epoch) ||
          this.eviction()?.generationId === id ||
          !row?.cacheObject ||
          row.reconciledEpoch !== epoch ||
          !this.accepted(row)
        )
          return undefined;
        const token = randomUUID();
        this.db.insert(pins).values({ token, generationId: id }).run();
        if (recordPlayback)
          this.db
            .update(generations)
            .set({ lastPlayedAt: this.time() })
            .where(eq(generations.id, id))
            .run();
        if (!recordPlayback) this.operationPins.add(token);
        return token;
      },
      { behavior: 'immediate' },
    );
  }

  /** Retain potential writer ownership across commands; ordinary unpin cannot release it. */
  retainWriter(epoch: string, id: string): boolean {
    const result = this.db.transaction(
      () => {
        const row = this.get(id);
        if (
          !this.current(epoch) ||
          this.eviction()?.generationId === id ||
          !row?.cacheObject ||
          row.reconciledEpoch !== epoch ||
          !this.accepted(row)
        )
          return { retained: false, created: false };
        const created =
          this.db
            .insert(writers)
            .values({ generationId: id, token: randomUUID() })
            .onConflictDoNothing()
            .run().changes === 1;
        return { retained: true, created };
      },
      { behavior: 'immediate' },
    );
    if (result.created)
      this.logger?.info(
        { event: 'retrieval.writer_retained', generationId: id },
        'Writer barrier retained',
      );
    return result.retained;
  }

  /** Exact old reader tokens may close after fencing, but cannot release a newer reader's pin. */
  unpin(id: string, token: string): boolean {
    return this.db.transaction(
      () => {
        const changed = this.db
          .delete(pins)
          .where(and(eq(pins.generationId, id), eq(pins.token, token)))
          .run().changes;
        if (changed && !this.operationPins.has(token))
          this.db
            .update(generations)
            .set({ lastPlayedAt: this.time() })
            .where(eq(generations.id, id))
            .run();
        if (changed) this.operationPins.delete(token);
        return changed === 1;
      },
      { behavior: 'immediate' },
    );
  }

  /** Trusted sheet/favourite coordination only; no profile identifiers enter cache metadata. */
  touch(epoch: string, id: string, priority: number, favourite: boolean): boolean {
    natural(priority);
    if (typeof favourite !== 'boolean') throw new RangeError('Invalid cache protection');
    return this.db.transaction(
      () => {
        if (!this.current(epoch) || this.eviction()?.generationId === id) return false;
        return (
          this.db
            .update(generations)
            .set({ priority, favourite, lastOpenedAt: this.time() })
            .where(eq(generations.id, id))
            .run().changes === 1
        );
      },
      { behavior: 'immediate' },
    );
  }

  /** Re-evaluates pressure under the SQLite lock before blocking this generation's new users. */
  claimEviction(
    epoch: string,
    id: string,
    demand: CacheReservation,
  ): CacheEvictionClaim | undefined {
    if (this.readonlyPayloads) return undefined;
    return this.db.transaction(
      () => {
        if (!this.current(epoch) || this.eviction()) return undefined;
        const rows = this.list();
        if (rows.some((row) => row.reconciledEpoch !== epoch)) return undefined;
        const row = rows.find((candidate) => candidate.id === id);
        if (!row?.cacheObject) return undefined;
        const decision = this.decide(rows, demand);
        if (decision.state !== 'evict' || decision.entryId !== id) return undefined;
        if (!this.files.canCancelEviction(id, row.cacheObject)) return undefined;
        const token = randomUUID();
        this.db
          .insert(eviction)
          .values({ id: 1, generationId: id, token, reason: decision.reason })
          .run();
        return { token, generation: row };
      },
      { behavior: 'immediate' },
    );
  }

  /** Recovers the durable claim after restart; finishing still requires fresh terminal proof. */
  resumeEviction(epoch: string): CacheEvictionClaim | undefined {
    if (this.readonlyPayloads) return undefined;
    return this.db.transaction(
      () => {
        if (!this.current(epoch)) return undefined;
        const pending = this.eviction();
        const generation = pending ? this.get(pending.generationId) : undefined;
        return pending && generation ? { token: pending.token, generation } : undefined;
      },
      { behavior: 'immediate' },
    );
  }

  /** Only an unmoved owned directory can cancel; its transfer evidence must be renewed. */
  cancelEviction(epoch: string, token: string): boolean {
    if (this.readonlyPayloads) return false;
    return this.db.transaction(
      () => {
        const pending = this.eviction();
        if (!this.current(epoch) || pending?.token !== token) return false;
        const row = this.get(pending.generationId);
        if (!row?.cacheObject || !this.files.canCancelEviction(row.id, row.cacheObject))
          return false;
        this.db
          .update(generations)
          .set({
            reconciledEpoch: null,
            verifiedRanges: [],
            coverageRevision: row.coverageRevision + 1,
          })
          .where(eq(generations.id, row.id))
          .run();
        this.db.delete(eviction).where(eq(eviction.id, 1)).run();
        return true;
      },
      { behavior: 'immediate' },
    );
  }

  /** Removes only a terminally retired owned payload without reader pins; failure keeps the durable claim and budget. */
  finishEviction(
    epoch: string,
    token: string,
    proof: CacheEvictionProof,
  ): 'evicted' | 'unconfirmed' | 'stale_epoch' {
    if (this.readonlyPayloads) return 'unconfirmed';
    try {
      const result = this.db.transaction(
        () => {
          if (!this.current(epoch)) return { state: 'stale_epoch' as const };
          const pending = this.eviction();
          if (pending?.token !== token || pending.generationId !== proof.generationId)
            return { state: 'unconfirmed' as const };
          const row = this.get(pending.generationId);
          if (
            !row?.cacheObject ||
            !this.sameBinding(row, proof) ||
            proof.transferRemoved !== true ||
            proof.descriptorsClosed !== true ||
            row.favourite ||
            this.db.select().from(pins).where(eq(pins.generationId, row.id)).get()
          )
            return { state: 'unconfirmed' as const };
          const releasedPayloadBytes = this.files.removePayload(row.id, row.cacheObject);
          this.db.delete(writers).where(eq(writers.generationId, row.id)).run();
          this.db.delete(eviction).where(eq(eviction.id, 1)).run();
          this.db.delete(generations).where(eq(generations.id, row.id)).run();
          return {
            state: 'evicted' as const,
            generationId: row.id,
            releasedPayloadBytes,
            reason: pending.reason,
          };
        },
        { behavior: 'immediate' },
      );
      if (result.state === 'evicted')
        this.logger?.info(
          {
            event: 'retrieval.evicted',
            generationId: result.generationId,
            reason: result.reason,
            releasedPayloadBytes: result.releasedPayloadBytes,
          },
          'Owned cache payload evicted',
        );
      return result.state;
    } catch {
      // The categorical boundary retains the intent; raw OS paths/errors never enter logs.
      this.logger?.warn(
        { event: 'retrieval.eviction_unconfirmed' },
        'Cache eviction could not be confirmed',
      );
      return 'unconfirmed';
    }
  }

  private eviction() {
    return this.db.select().from(eviction).where(eq(eviction.id, 1)).get();
  }

  private get(id: string): CacheGeneration | undefined {
    return this.db.select().from(generations).where(eq(generations.id, id)).get();
  }
  private current(epoch: string): boolean {
    return this.db.select().from(runtime).where(eq(runtime.id, 1)).get()?.epoch === epoch;
  }
  private time(): number {
    const now = this.now();
    natural(now);
    return now;
  }
  private sameBinding(
    a: Pick<CacheGeneration, 'attemptId' | 'backend' | 'upstreamReference' | 'sourceId'>,
    b: Pick<CacheGenerationRequest, 'attemptId' | 'backend' | 'upstreamReference' | 'sourceId'>,
  ): boolean {
    return (
      a.attemptId === b.attemptId &&
      a.backend === b.backend &&
      a.upstreamReference === b.upstreamReference &&
      a.sourceId === b.sourceId
    );
  }
  private accepted(
    request: Pick<CacheGenerationRequest, 'attemptId' | 'backend' | 'upstreamReference'>,
  ): boolean {
    const row = this.db.select().from(attempts).where(eq(attempts.id, request.attemptId)).get();
    return (
      row?.state === 'accepted' &&
      row.backend === request.backend &&
      row.upstreamReference === request.upstreamReference
    );
  }

  private decide(
    rows: readonly CacheGeneration[],
    demand: CacheReservation,
    now = this.time(),
    creatingId?: string,
  ): CacheDecision {
    const pending = this.eviction();
    const sample: CacheSample = this.files.sample(
      rows.map((row) => ({
        ...row,
        creating: row.id === creatingId,
        evicting: pending?.generationId === row.id,
      })),
    );
    const readers = this.db.select().from(pins).all();
    let remaining = 0n;
    let allocated = 0n;
    const entries: CacheEntry[] = rows.map((row) => {
      const physical = sample.allocated.get(row.id);
      if (physical === undefined) throw new Error('Incomplete cache allocation sample');
      natural(physical);
      allocated += BigInt(physical);
      remaining += BigInt(Math.max(0, row.reservedBytes - physical));
      return {
        id: row.id,
        bytes: physical,
        lastOpenedAt: row.lastOpenedAt,
        lastPlayedAt: row.lastPlayedAt,
        favouriteBytes: row.favourite ? physical : 0,
        activeReaders: readers.filter((pin) => pin.generationId === row.id).length,
        priority: row.priority,
      };
    });
    natural(sample.space.cacheBytes);
    if (allocated > BigInt(sample.space.cacheBytes))
      throw new Error('Inconsistent cache allocation sample');
    const committed = BigInt(sample.space.cacheBytes) + remaining;
    if (committed > BigInt(Number.MAX_SAFE_INTEGER))
      throw new RangeError('Cache allocation exceeds supported quantity');
    return decideCacheReservation(
      sample.space,
      Number(committed),
      entries,
      demand,
      now,
      this.ownerLimit,
    );
  }
}
