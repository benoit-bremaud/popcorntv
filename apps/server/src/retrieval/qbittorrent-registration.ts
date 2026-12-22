import type { RetrievalServerConfig } from './server-config.js';
import type { FastifyBaseLogger } from 'fastify';
import { observeQbittorrentTransfer } from './qbittorrent-control.js';
import type { QbittorrentClientIdentity, QbittorrentSnapshot } from './qbittorrent-control.js';
import type { RegistrationRepository } from './registration-repository.js';
import type {
  RegistrationPlan,
  RegistrationRetirementProof,
  RegistrationSelection,
} from './registration-repository.js';
import { admitTorrentMetainfo } from './torrent-metainfo.js';
import type { AdmittedTorrentMetainfo } from './torrent-metainfo.js';

/** Local controller proofs, never fields copied from a remote qBittorrent response. */
export interface StoppedRegistrationProof extends QbittorrentClientIdentity {
  readonly attemptId: string;
  readonly observedAtMs: number;
  readonly payloadWritesBlocked: boolean;
  readonly dispatcherFinal: boolean;
  readonly sourcePolicyEnforced: boolean;
}

export interface StoppedRegistrationSnapshot {
  readonly client: QbittorrentSnapshot;
  readonly proof: StoppedRegistrationProof;
}

/**
 * Qualified private controller owns authentication, bounds, the read-only registration view
 * and exact fixed-payload mapping. It checks canDispatch after awaited proofs, immediately
 * before its sole registration POST. A stopped add receipt alone never proves acceptance.
 * read must independently fence possible late dispatchers before proving dispatcherFinal.
 * The existing empty-installation operator controller is not this implementation.
 */
export interface StoppedRegistrationTransport {
  registerStopped(
    plan: RegistrationPlan,
    metainfo: Uint8Array,
    canDispatch: () => boolean,
    signal: AbortSignal,
  ): Promise<void>;
  read(
    plan: RegistrationPlan,
    signal: AbortSignal,
  ): Promise<StoppedRegistrationSnapshot | undefined>;
}

/** Separately qualified local finality observer; no source mutation is performed by this API.
 * The provider must fence delayed dispatch and prevent saved-state adoption before issuing proof.
 * Actual controller/provider composition is intentionally not enabled by this interface.
 */
export interface RegistrationRetirementTransport {
  readRetirement(
    plan: RegistrationPlan,
    signal: AbortSignal,
  ): Promise<RegistrationRetirementProof | undefined>;
}

export type StoppedRegistrationResult =
  | { readonly state: 'accepted'; readonly plan: RegistrationPlan }
  | { readonly state: 'uncertain' | 'retired'; readonly attemptId: string }
  | { readonly state: 'busy' | 'stopped' | 'refused' | 'conflict' };

/** `inadmissible`: the metainfo or source was refused before any registration was claimed. */
export type RegistrationSubmitResult =
  StoppedRegistrationResult | { readonly state: 'inadmissible' };

export interface RegistrationRequest {
  readonly targetId: string;
  readonly sourceId: string;
  readonly reference: string;
  readonly expectedBytes: number;
  readonly metainfo: Uint8Array;
}

export interface RegistrationSource extends RegistrationSelection {
  readonly targetId: string;
}

const CLIENT_KEYS = ['installationId', 'clientId', 'namespaceId', 'storageId'] as const;

/** Positive exact stopped evidence only; hints never authorize cache bytes or a start. */
export function confirmsStoppedRegistration(
  plan: RegistrationPlan,
  raw: StoppedRegistrationSnapshot,
  now: number,
): boolean {
  const proof = raw.proof;
  if (
    plan.dispatchedAtMs === null ||
    !Number.isSafeInteger(now) ||
    now < 0 ||
    !proof ||
    !raw.client?.authority ||
    !CLIENT_KEYS.every((key) => proof[key] === plan[key]) ||
    proof.attemptId !== plan.attemptId ||
    !Number.isSafeInteger(proof.observedAtMs) ||
    proof.observedAtMs < plan.dispatchedAtMs ||
    proof.observedAtMs > now ||
    now - proof.observedAtMs > 5000 ||
    raw.client.authority.observedAtMs < plan.dispatchedAtMs ||
    proof.payloadWritesBlocked !== true ||
    proof.dispatcherFinal !== true ||
    proof.sourcePolicyEnforced !== true
  )
    return false;
  const observed = observeQbittorrentTransfer(
    {
      generationId: plan.attemptId,
      attemptId: plan.attemptId,
      backend: 'qbittorrent',
      upstreamReference: plan.reference,
      sourceId: plan.sourceId,
      expectedBytes: plan.expectedBytes,
      layoutFingerprint: plan.layoutFingerprint,
    },
    plan,
    raw.client,
    now,
  );
  const info: unknown = Array.isArray(raw.client.info) ? raw.client.info[0] : undefined;
  const props = raw.client.properties;
  return (
    observed !== undefined &&
    observed.phase === 'paused' &&
    observed.vpnReady &&
    observed.ratePolicyEnforced &&
    observed.sequential &&
    observed.completedPieces.length === 0 &&
    record(info) &&
    info.downloaded === 0 &&
    info.completed === 0 &&
    info.progress === 0 &&
    record(props) &&
    props.total_downloaded === 0 &&
    Array.isArray(raw.client.pieceStates) &&
    raw.client.pieceStates.every((state) => state === 0)
  );
}

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Writes at most once per durable attempt; retry/restart only positively reconciles it. */
export class QbittorrentRegistration {
  private readonly client: QbittorrentClientIdentity;
  private readonly abort = new AbortController();
  private active: Promise<RegistrationSubmitResult> | undefined;

  constructor(
    private readonly repository: RegistrationRepository,
    private readonly transport: StoppedRegistrationTransport,
    client: QbittorrentClientIdentity,
    private readonly allowedTrackers: () => readonly string[],
    private readonly sourceAllowed: (source: RegistrationSource) => boolean,
    private readonly logger: Pick<FastifyBaseLogger, 'warn'>,
    private readonly now: () => number = Date.now,
    private readonly timeoutMs = 10_000,
    private readonly archiveMovie?: RetrievalServerConfig['archiveMovie'],
  ) {
    if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 60_000)
      throw new RangeError('Invalid registration timeout');
    this.client = Object.freeze({
      installationId: client.installationId,
      clientId: client.clientId,
      namespaceId: client.namespaceId,
      storageId: client.storageId,
    });
  }

  submit(request: RegistrationRequest, caller?: AbortSignal): Promise<RegistrationSubmitResult> {
    // Capture trusted scalar identities before any awaited continuation can observe mutation.
    const identity = Object.freeze({
      targetId: request.targetId,
      sourceId: request.sourceId,
      reference: request.reference,
      expectedBytes: request.expectedBytes,
    });
    return this.run(async (signal, remember) => {
      signal.throwIfAborted();
      const admitted = admitTorrentMetainfo(
        request.metainfo,
        identity,
        this.allowedTrackers(),
        this.archiveMovie,
      );
      if (admitted.state !== 'admitted') return { state: 'inadmissible' };
      const artifact = admitted.artifact;
      const candidate = {
        ...this.client,
        reference: artifact.reference,
        sourceId: identity.sourceId,
        sourceName: artifact.sourceName,
        expectedBytes: artifact.layout.fileSize,
        layoutFingerprint: artifact.layoutFingerprint,
      };
      // Source/media eligibility is supplied by the qualified source engine, not publication metadata.
      if (this.sourceAllowed(Object.freeze({ ...candidate, targetId: identity.targetId })) !== true)
        return { state: 'inadmissible' };
      const claim = this.repository.claim(identity.targetId, candidate);
      if (!('plan' in claim)) return { state: claim.state };
      const plan = claim.plan;
      remember(plan.attemptId);
      if (claim.state === 'created') {
        signal.throwIfAborted();
        if (!this.policyCurrent(plan, artifact) || !this.repository.beginDispatch(plan))
          return { state: 'uncertain', attemptId: plan.attemptId };
        const dispatched = this.repository.find(plan.attemptId);
        if (!dispatched) return { state: 'uncertain', attemptId: plan.attemptId };
        try {
          await this.transport.registerStopped(
            dispatched,
            artifact.copyMetainfo(),
            () =>
              !signal.aborted &&
              this.repository.isDispatchCurrent(dispatched) &&
              this.policyCurrent(dispatched, artifact),
            signal,
          );
          signal.throwIfAborted();
        } catch {
          this.logger.warn(
            { event: 'retrieval.registration.dispatch_unconfirmed' },
            'Stopped registration remains uncertain',
          );
          return { state: 'uncertain', attemptId: plan.attemptId };
        }
      }
      return this.lookup(plan.attemptId, signal);
    }, caller);
  }

  /** Resource preflight only: no source grant, and unresolved durable dispatch blocks new IO. */
  canPrepareSource(): boolean {
    return (
      !this.abort.signal.aborted &&
      this.active === undefined &&
      this.repository.pending(this.client) === undefined
    );
  }

  /** Existing plans are lookup-only even if no live demand survives a server restart. */
  reconcile(attemptId: string, caller?: AbortSignal): Promise<StoppedRegistrationResult> {
    return this.run((signal, remember) => this.lookup(attemptId, signal, remember), caller);
  }

  /** Observe independent retirement in the same occupied channel; never replay registration. */
  reconcileRetirement(
    attemptId: string,
    transport: RegistrationRetirementTransport,
    caller?: AbortSignal,
  ): Promise<StoppedRegistrationResult> {
    return this.run(async (signal, remember) => {
      signal.throwIfAborted();
      if (this.repository.isRetiredUnaccepted(attemptId, this.client))
        return { state: 'retired', attemptId };
      const plan = this.repository.find(attemptId);
      if (
        !plan ||
        plan.state !== 'uncertain' ||
        !CLIENT_KEYS.every((key) => plan[key] === this.client[key])
      )
        return { state: 'refused' };
      remember(attemptId);
      const proof = await transport.readRetirement(plan, signal);
      signal.throwIfAborted();
      return proof && this.repository.retireUnaccepted(plan, proof)
        ? { state: 'retired', attemptId }
        : { state: 'uncertain', attemptId };
    }, caller);
  }

  /** Drains this channel only; it is not writer finality, retirement or cache-release proof. */
  async drain(): Promise<boolean> {
    this.abort.abort();
    if (this.active) {
      try {
        await this.bounded(
          // log: n/a — settlement only; the drained operation reports its own failure
          this.active.catch(() => undefined),
          AbortSignal.timeout(this.timeoutMs),
        );
      } catch {
        // log: n/a — false explicitly reports an undrained private operation.
        return false;
      }
    }
    return !this.active;
  }

  private policyCurrent(plan: RegistrationPlan, artifact: AdmittedTorrentMetainfo): boolean {
    if (this.sourceAllowed(plan) !== true) return false;
    const outbound = artifact.copyMetainfo();
    const current = admitTorrentMetainfo(outbound, plan, this.allowedTrackers(), this.archiveMovie);
    return (
      current.state === 'admitted' && Buffer.from(current.artifact.copyMetainfo()).equals(outbound)
    );
  }

  private async lookup(
    attemptId: string,
    signal: AbortSignal,
    remember: (id: string) => void = () => undefined,
  ): Promise<StoppedRegistrationResult> {
    signal.throwIfAborted();
    const plan = this.repository.find(attemptId);
    if (!plan || !CLIENT_KEYS.every((key) => plan[key] === this.client[key]))
      return { state: 'refused' };
    remember(attemptId);
    if (plan.state === 'accepted') return { state: 'accepted', plan };
    if (plan.dispatchedAtMs === null) return { state: 'uncertain', attemptId };
    const raw = await this.transport.read(plan, signal);
    signal.throwIfAborted();
    if (
      !raw ||
      !confirmsStoppedRegistration(plan, raw, this.now()) ||
      this.sourceAllowed(plan) !== true ||
      !this.repository.accept(plan)
    )
      return { state: 'uncertain', attemptId };
    const accepted = this.repository.find(attemptId);
    return accepted?.state === 'accepted'
      ? { state: 'accepted', plan: accepted }
      : { state: 'uncertain', attemptId };
  }

  private async run<Result extends RegistrationSubmitResult>(
    use: (signal: AbortSignal, remember: (attemptId: string) => void) => Promise<Result>,
    caller?: AbortSignal,
  ): Promise<Result | StoppedRegistrationResult> {
    if (this.abort.signal.aborted) return { state: 'stopped' };
    if (this.active) return { state: 'busy' };
    const signal = AbortSignal.any([
      this.abort.signal,
      AbortSignal.timeout(this.timeoutMs),
      ...(caller ? [caller] : []),
    ]);
    let retained: string | undefined;
    const operation = use(signal, (attemptId) => {
      retained = attemptId;
    }).finally(() => {
      this.active = undefined;
    });
    this.active = operation;
    try {
      return await this.bounded(operation, signal);
    } catch {
      this.logger.warn(
        { event: 'retrieval.registration.operation_unconfirmed' },
        'Registration operation did not confirm',
      );
      return retained ? { state: 'uncertain', attemptId: retained } : { state: 'refused' };
    }
  }

  private async bounded<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
    let cancel: () => void = () => undefined;
    const cancelled = new Promise<never>((_resolve, reject) => {
      cancel = () => reject(new Error('Private registration cancelled'));
      signal.addEventListener('abort', cancel, { once: true });
      if (signal.aborted) cancel();
    });
    try {
      return await Promise.race([operation, cancelled]);
    } finally {
      signal.removeEventListener('abort', cancel);
    }
  }
}
