import { and, eq, isNotNull, isNull, ne } from 'drizzle-orm';
import type { AppDatabase } from '../db/index.js';
import {
  preparationAttempts as attempts,
  preparationTargets as targets,
  retrievalRegistrations as registrations,
} from '../db/schema.js';
import { PreparationRequestRepository } from '../discover/preparation-request-repository.js';
import { hasControlChar } from '../library/path-guard.js';
import type { QbittorrentClientIdentity } from './qbittorrent-control.js';

export interface RegistrationSelection extends QbittorrentClientIdentity {
  readonly reference: string;
  readonly sourceId: string;
  readonly sourceName: string;
  readonly expectedBytes: number;
  readonly layoutFingerprint: string;
}

/** Durable registration slot, distinct from a later allocated cache generation. */
export interface RegistrationPlan extends RegistrationSelection {
  readonly attemptId: string;
  readonly targetId: string;
  readonly state: 'uncertain' | 'accepted';
  readonly dispatchedAtMs: number | null;
}

/** Trusted local provider evidence; never a browser or qBittorrent response attestation.
 * providerFinal covers saved-state non-reuse and permanently excludes later acceptance.
 * A removed container or an absent torrent alone proves neither of these conditions.
 */
export interface RegistrationRetirementProof {
  readonly plan: RegistrationPlan;
  readonly observedAtMs: number;
  readonly dispatcherFenced: boolean;
  readonly providerFinal: boolean;
}

export type RegistrationClaim =
  | { readonly state: 'created' | 'existing'; readonly plan: RegistrationPlan }
  | { readonly state: 'refused' | 'conflict' };

const CLIENT_KEYS = ['installationId', 'clientId', 'namespaceId', 'storageId'] as const;
const SELECTION_KEYS = [
  ...CLIENT_KEYS,
  'reference',
  'sourceId',
  'sourceName',
  'expectedBytes',
  'layoutFingerprint',
] as const;
const UUID = /^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/;

function validate(selection: RegistrationSelection): void {
  if (
    !CLIENT_KEYS.every(
      (key) =>
        typeof selection[key] === 'string' &&
        selection[key].length > 0 &&
        selection[key].length <= 128 &&
        !hasControlChar(selection[key]),
    ) ||
    !/^[\da-f]{40}$/.test(selection.reference) ||
    !/^[\da-f]{64}$/.test(selection.layoutFingerprint) ||
    !Number.isSafeInteger(selection.expectedBytes) ||
    selection.expectedBytes < 1 ||
    typeof selection.sourceId !== 'string' ||
    selection.sourceId.length < 1 ||
    selection.sourceId.length > 256 ||
    hasControlChar(selection.sourceId) ||
    typeof selection.sourceName !== 'string' ||
    Buffer.byteLength(selection.sourceName) < 1 ||
    Buffer.byteLength(selection.sourceName) > 255 ||
    hasControlChar(selection.sourceName) ||
    selection.sourceName === '.' ||
    selection.sourceName === '..' ||
    /[\\/:]/.test(selection.sourceName)
  )
    throw new RangeError('Invalid registration selection');
}

function same(selection: RegistrationSelection, other: RegistrationSelection): boolean {
  return SELECTION_KEYS.every((key) => selection[key] === other[key]);
}

/** Atomic write-ahead dispatch and positive acceptance; never retires on absent client data. */
export class RegistrationRepository {
  private readonly preparation: PreparationRequestRepository;

  constructor(
    private readonly db: AppDatabase,
    private readonly authorizedDemand: (targetId: string) => boolean,
    private readonly now: () => number = Date.now,
  ) {
    this.preparation = new PreparationRequestRepository(db, {
      now: () => new Date(this.now()),
      hasAuthorizedTransientDemand: authorizedDemand,
    });
  }

  claim(targetId: string, selection: RegistrationSelection): RegistrationClaim {
    if (!UUID.test(targetId)) throw new RangeError('Invalid registration target');
    validate(selection);
    return this.db.transaction(
      () => {
        const current = this.findTarget(targetId);
        if (current)
          return same(current, selection)
            ? { state: 'existing', plan: current }
            : { state: 'conflict' };
        if (!this.eligible(targetId) || this.pendingDispatch(selection))
          return { state: 'refused' };
        const collision = this.db
          .select({ id: registrations.attemptId })
          .from(registrations)
          .innerJoin(attempts, eq(attempts.id, registrations.attemptId))
          .where(
            and(eq(registrations.reference, selection.reference), ne(attempts.state, 'retired')),
          )
          .get();
        if (collision) return { state: 'conflict' };
        const historical = this.db
          .select({ id: attempts.id })
          .from(attempts)
          .where(
            and(
              eq(attempts.backend, 'qbittorrent'),
              eq(attempts.upstreamReference, selection.reference),
              ne(attempts.state, 'retired'),
            ),
          )
          .get();
        if (historical) return { state: 'conflict' };
        const attemptId = this.preparation.claim(targetId, 'qbittorrent');
        if (!attemptId) return { state: 'refused' };
        if (!UUID.test(attemptId)) throw new Error('Invalid generated registration identity');
        this.db
          .insert(registrations)
          .values({
            attemptId,
            reference: selection.reference,
            sourceId: selection.sourceId,
            sourceName: selection.sourceName,
            expectedBytes: selection.expectedBytes,
            layoutFingerprint: selection.layoutFingerprint,
            installationId: selection.installationId,
            clientId: selection.clientId,
            namespaceId: selection.namespaceId,
            storageId: selection.storageId,
          })
          .run();
        const plan = this.find(attemptId);
        if (!plan) throw new Error('Registration plan missing after insertion');
        return { state: 'created', plan };
      },
      { behavior: 'immediate' },
    );
  }

  /** Existing plans are observed only; even an undispatched plan is never silently replayed. */
  find(attemptId: string): RegistrationPlan | undefined {
    const row = this.db
      .select({
        registration: registrations,
        targetId: attempts.targetId,
        state: attempts.state,
        backend: attempts.backend,
        reference: attempts.upstreamReference,
      })
      .from(registrations)
      .innerJoin(attempts, eq(attempts.id, registrations.attemptId))
      .where(eq(registrations.attemptId, attemptId))
      .get();
    if (
      !row ||
      row.state === 'retired' ||
      row.backend !== 'qbittorrent' ||
      (row.state === 'accepted' && row.reference !== row.registration.reference)
    )
      return undefined;
    validate(row.registration);
    if (!UUID.test(row.registration.attemptId) || !UUID.test(row.targetId))
      throw new RangeError('Invalid persisted registration identity');
    return Object.freeze({ ...row.registration, targetId: row.targetId, state: row.state });
  }

  /** Commits the one dispatch before IO. Crashes or failed IO never reset this marker. */
  beginDispatch(plan: RegistrationPlan): boolean {
    return this.db.transaction(
      () => {
        const current = this.find(plan.attemptId);
        if (
          !current ||
          current.targetId !== plan.targetId ||
          !same(current, plan) ||
          current.state !== 'uncertain' ||
          current.dispatchedAtMs !== null ||
          !this.eligible(current.targetId) ||
          this.pendingDispatch(current, current.attemptId)
        )
          return false;
        return (
          this.db
            .update(registrations)
            .set({ dispatchedAtMs: this.time() })
            .where(
              and(
                eq(registrations.attemptId, plan.attemptId),
                isNull(registrations.dispatchedAtMs),
              ),
            )
            .run().changes === 1
        );
      },
      { behavior: 'immediate' },
    );
  }

  /** Bounded restart discovery; retains old authority and never grants dispatch or adoption. */
  pending(client: QbittorrentClientIdentity): RegistrationPlan | undefined {
    const id = this.pendingId(client);
    return id ? this.find(id) : undefined;
  }

  /** Transport must recheck this permit after its own awaited proofs, immediately before POST. */
  isDispatchCurrent(plan: RegistrationPlan): boolean {
    const current = this.find(plan.attemptId);
    return (
      current !== undefined &&
      current.state === 'uncertain' &&
      current.dispatchedAtMs !== null &&
      current.targetId === plan.targetId &&
      same(current, plan) &&
      this.eligible(current.targetId) &&
      !this.pendingDispatch(current, current.attemptId)
    );
  }

  /** Called only after fresh exact stopped and independently final writer/barrier proof. */
  accept(plan: RegistrationPlan): boolean {
    return this.db.transaction(
      () => {
        const current = this.find(plan.attemptId);
        return (
          current !== undefined &&
          current.targetId === plan.targetId &&
          same(current, plan) &&
          current.dispatchedAtMs !== null &&
          this.preparation.accept(plan.attemptId, current.reference)
        );
      },
      { behavior: 'immediate' },
    );
  }

  /** Preserve the original registration binding; retire only uncertain, unaccepted work. */
  retireUnaccepted(plan: RegistrationPlan, proof: RegistrationRetirementProof): boolean {
    return this.db.transaction(
      () => {
        const current = this.find(plan.attemptId);
        if (
          !current ||
          current.state !== 'uncertain' ||
          plan.state !== 'uncertain' ||
          current.targetId !== plan.targetId ||
          current.dispatchedAtMs !== plan.dispatchedAtMs ||
          !same(current, plan) ||
          !proof?.plan ||
          proof.plan.state !== 'uncertain' ||
          proof.plan.attemptId !== current.attemptId ||
          proof.plan.targetId !== current.targetId ||
          proof.plan.dispatchedAtMs !== current.dispatchedAtMs ||
          !same(current, proof.plan) ||
          proof.dispatcherFenced !== true ||
          proof.providerFinal !== true
        )
          return false;
        const now = this.time();
        if (
          !Number.isSafeInteger(proof.observedAtMs) ||
          proof.observedAtMs < (current.dispatchedAtMs ?? 0) ||
          proof.observedAtMs > now ||
          now - proof.observedAtMs > 5000
        )
          return false;
        return this.preparation.retire(current.attemptId, {
          reason: 'not_accepted',
          dispatcherFenced: true,
          providerFinal: true,
        });
      },
      { behavior: 'immediate' },
    );
  }

  /** Durable success lookup after a lost application reply; never repeats provider IO. */
  isRetiredUnaccepted(attemptId: string, client: QbittorrentClientIdentity): boolean {
    const row = this.db
      .select({ registration: registrations, targetId: attempts.targetId })
      .from(registrations)
      .innerJoin(attempts, eq(attempts.id, registrations.attemptId))
      .where(
        and(
          eq(attempts.id, attemptId),
          eq(attempts.backend, 'qbittorrent'),
          eq(attempts.state, 'retired'),
          eq(attempts.retirementReason, 'not_accepted'),
          isNull(attempts.upstreamReference),
        ),
      )
      .get();
    if (!row) return false;
    validate(row.registration);
    return (
      UUID.test(row.registration.attemptId) &&
      UUID.test(row.targetId) &&
      CLIENT_KEYS.every((key) => row.registration[key] === client[key])
    );
  }

  /** Observe the original target attempt without dispatching or selecting replacement authority. */
  findTarget(targetId: string): RegistrationPlan | undefined {
    const row = this.db
      .select({ id: attempts.id })
      .from(attempts)
      .where(and(eq(attempts.targetId, targetId), ne(attempts.state, 'retired')))
      .get();
    return row ? this.find(row.id) : undefined;
  }

  private pendingDispatch(client: QbittorrentClientIdentity, except = ''): boolean {
    return this.pendingId(client, except) !== undefined;
  }

  private pendingId(client: QbittorrentClientIdentity, except = ''): string | undefined {
    return this.db
      .select({ id: registrations.attemptId })
      .from(registrations)
      .innerJoin(attempts, eq(attempts.id, registrations.attemptId))
      .where(
        and(
          eq(registrations.installationId, client.installationId),
          eq(registrations.clientId, client.clientId),
          isNotNull(registrations.dispatchedAtMs),
          eq(attempts.state, 'uncertain'),
          ne(registrations.attemptId, except),
        ),
      )
      .limit(1)
      .get()?.id;
  }

  /** Preflight new source IO against the same fresh local resolution and demand as claiming. */
  canPrepare(targetId: string): boolean {
    return UUID.test(targetId) && this.eligible(targetId);
  }

  private eligible(targetId: string): boolean {
    const target = this.db.select().from(targets).where(eq(targets.id, targetId)).get();
    const now = this.time();
    return (
      target?.kind === 'movie' &&
      target.season === -1 &&
      target.episode === -1 &&
      target.resolution === 'needs_preparation' &&
      target.observedAtMs !== null &&
      target.validUntilMs !== null &&
      target.observedAtMs <= now &&
      now < target.validUntilMs &&
      this.authorizedDemand(targetId) === true
    );
  }

  private time(): number {
    const now = this.now();
    if (!Number.isSafeInteger(now) || now < 0) throw new RangeError('Invalid registration clock');
    return now;
  }
}
