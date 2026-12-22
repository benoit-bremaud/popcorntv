import { setTimeout as delay } from 'node:timers/promises';
import type { FastifyBaseLogger } from 'fastify';
import { hasControlChar } from '../library/path-guard.js';
import type { CacheTransfer } from './cache.js';
import { fingerprintPreparationLayout, MAX_PREPARATION_PIECES } from './verified-ranges.js';
import type { PreparationPieceLayout } from './verified-ranges.js';

export interface QbittorrentClientIdentity {
  readonly installationId: string;
  readonly clientId: string;
  readonly namespaceId: string;
  readonly storageId: string;
}

/** Local operator-verified authority, not fields read from a torrent/source or HTTP browser. */
export interface QbittorrentAuthority extends QbittorrentClientIdentity {
  readonly observedAtMs: number;
  readonly vpnReady: boolean;
  readonly ratePolicyEnforced: boolean;
}

export interface QbittorrentBinding extends CacheTransfer {
  readonly expectedBytes: number;
  readonly layoutFingerprint: string;
}

/** Each raw response is bounded before decoding by the authenticated private transport. */
export interface QbittorrentSnapshot {
  readonly authority: QbittorrentAuthority;
  readonly info: unknown;
  readonly properties: unknown;
  readonly files: unknown;
  readonly pieceHashes: unknown;
  readonly pieceStates: unknown;
}

export interface QbittorrentCommand {
  readonly path:
    '/api/v2/torrents/stop' | '/api/v2/torrents/start' | '/api/v2/torrents/setDownloadLimit';
  readonly fields: Readonly<{ hashes: string; limit?: string }>;
  readonly binding: QbittorrentBinding;
  readonly client: QbittorrentClientIdentity;
}

/**
 * Transport owns authentication, namespace/mount proofs, response limits and IO timeouts.
 * It revalidates the exact authority/binding immediately before each POST, never forwards
 * an arbitrary URL or `all`, and independently withdraws an unqualified owned client.
 * The existing empty-installation controller is not yet a qualified implementation.
 */
export interface QbittorrentControlTransport {
  read(binding: QbittorrentBinding, signal: AbortSignal): Promise<QbittorrentSnapshot | undefined>;
  post(command: QbittorrentCommand, signal: AbortSignal): Promise<void>;
}

/** Upstream piece telemetry remains hints; the cache hashes bytes before readiness/reads. */
export interface QbittorrentObservation {
  readonly observedAtMs: number;
  readonly binding: QbittorrentBinding;
  readonly phase: 'paused' | 'running' | 'failed';
  readonly downloadLimitBytesPerSecond: number;
  readonly vpnReady: boolean;
  readonly ratePolicyEnforced: boolean;
  readonly sequential: boolean;
  readonly layout: PreparationPieceLayout;
  readonly completedPieces: readonly number[];
}

export type QbittorrentControlResult =
  | { readonly state: 'confirmed'; readonly observation: QbittorrentObservation }
  | {
      readonly state:
        | 'busy'
        | 'unavailable'
        | 'unconfirmed'
        | 'vpn_unavailable'
        | 'unsupported'
        | 'stopped'
        | 'recovery_required';
    };

const UUID = /^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/;
const V1 = /^[\da-f]{40}$/;
const IDENTITY_KEYS = ['installationId', 'clientId', 'namespaceId', 'storageId'] as const;
const PAUSED = new Set(['stoppedDL', 'stoppedUP']);
const RUNNING = new Set(['downloading', 'stalledDL', 'uploading', 'stalledUP']);
const FAILED = new Set(['error', 'missingFiles']);

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}
function one(value: unknown): Record<string, unknown> | undefined {
  return Array.isArray(value) && value.length === 1 && record(value[0]) ? value[0] : undefined;
}
function rate(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= -1
    ? Math.max(0, value)
    : undefined;
}
function validBinding(value: QbittorrentBinding): void {
  if (
    value.backend !== 'qbittorrent' ||
    !UUID.test(value.generationId) ||
    !UUID.test(value.attemptId) ||
    !V1.test(value.upstreamReference) ||
    !/^[\da-f]{64}$/.test(value.layoutFingerprint) ||
    !Number.isSafeInteger(value.expectedBytes) ||
    value.expectedBytes < 1 ||
    typeof value.sourceId !== 'string' ||
    value.sourceId.length < 1 ||
    value.sourceId.length > 256 ||
    hasControlChar(value.sourceId)
  )
    throw new RangeError('Invalid owned qBittorrent binding');
}

function qualifiedAuthority(
  proof: QbittorrentAuthority,
  expected: QbittorrentClientIdentity,
  now: number,
): boolean {
  return (
    Boolean(proof) &&
    IDENTITY_KEYS.every((key) => proof[key] === expected[key]) &&
    Number.isSafeInteger(now) &&
    now >= 0 &&
    Number.isSafeInteger(proof.observedAtMs) &&
    proof.observedAtMs >= 0 &&
    proof.observedAtMs <= now &&
    now - proof.observedAtMs <= 5000 &&
    typeof proof.vpnReady === 'boolean' &&
    typeof proof.ratePolicyEnforced === 'boolean'
  );
}

/** Exactly one ownership tag, naming this attempt. */
function ownedByAttempt(value: string, attemptId: string): boolean {
  const tags = value
    .split(',')
    .map((tag) => tag.trim())
    .filter((tag) => tag.startsWith('pctv-attempt-'));
  return tags.length === 1 && tags[0] === `pctv-attempt-${attemptId}`;
}

function phaseOf(state: string): QbittorrentObservation['phase'] | undefined {
  if (PAUSED.has(state)) return 'paused';
  if (RUNNING.has(state)) return 'running';
  if (FAILED.has(state)) return 'failed';
  return undefined;
}

/** Bounded parallel arrays; one unknown hash or state refuses the whole observation. */
function pieceTelemetry(
  pieceHashes: unknown,
  pieceStates: unknown,
): { hashes: string[]; completed: number[] } | undefined {
  if (
    !Array.isArray(pieceHashes) ||
    !Array.isArray(pieceStates) ||
    pieceHashes.length > MAX_PREPARATION_PIECES ||
    pieceStates.length !== pieceHashes.length
  )
    return undefined;
  const hashes: string[] = [];
  const completed: number[] = [];
  for (const [index, hash] of pieceHashes.entries()) {
    if (typeof hash !== 'string') return undefined;
    hashes.push(hash);
    const state: unknown = pieceStates[index];
    if (state === 2) completed.push(index);
    else if (state !== 0 && state !== 1) return undefined;
  }
  return { hashes, completed };
}

/** VPN, rate policy and sequential mode are all proven by this observation. */
function qualified(observed: QbittorrentObservation): boolean {
  return observed.vpnReady && observed.ratePolicyEnforced && observed.sequential;
}
function admissible(observed: QbittorrentObservation): boolean {
  return qualified(observed) && observed.phase !== 'failed';
}
/** Zero means unlimited to the client, so it never satisfies a finite grant. */
function withinGrant(observed: QbittorrentObservation, limit: number): boolean {
  return (
    observed.downloadLimitBytesPerSecond !== 0 && observed.downloadLimitBytesPerSecond <= limit
  );
}

async function waitFor(ms: number, signal: AbortSignal): Promise<void> {
  await delay(ms, undefined, { signal });
}

/** Parses one exact single-file v1 job. Foreign, moving, hybrid and unknown snapshots refuse. */
export function observeQbittorrentTransfer(
  binding: QbittorrentBinding,
  expected: QbittorrentClientIdentity,
  raw: QbittorrentSnapshot,
  now: number,
): QbittorrentObservation | undefined {
  validBinding(binding);
  const proof = raw.authority;
  if (!qualifiedAuthority(proof, expected, now)) return undefined;
  const info = one(raw.info);
  const file = one(raw.files);
  const props = raw.properties;
  const root = `/data/${binding.generationId}`;
  const pathMatches = (path: unknown) => path === root || path === `${root}/`;
  if (
    !info ||
    !file ||
    !record(props) ||
    info.hash !== binding.upstreamReference ||
    info.infohash_v1 !== binding.upstreamReference ||
    info.infohash_v2 !== '' ||
    info.has_metadata !== true ||
    info.content_path !== `${root}/payload` ||
    !pathMatches(info.save_path) ||
    !pathMatches(props.save_path) ||
    info.auto_tmm !== false ||
    info.force_start !== false ||
    typeof info.seq_dl !== 'boolean' ||
    file.index !== 0 ||
    file.name !== 'payload' ||
    file.size !== binding.expectedBytes ||
    info.total_size !== binding.expectedBytes ||
    props.total_size !== binding.expectedBytes ||
    typeof info.tags !== 'string' ||
    info.tags.length > 4096 ||
    typeof info.state !== 'string'
  )
    return undefined;
  if (!ownedByAttempt(info.tags, binding.attemptId)) return undefined;
  const phase = phaseOf(info.state);
  const limit = rate(info.dl_limit);
  if (
    !phase ||
    limit === undefined ||
    rate(props.dl_limit) !== limit ||
    typeof props.piece_size !== 'number' ||
    (props.tailPaddingBytes !== undefined && typeof props.tailPaddingBytes !== 'number')
  )
    return undefined;
  const pieces = pieceTelemetry(raw.pieceHashes, raw.pieceStates);
  if (!pieces) return undefined;
  const layout = Object.freeze({
    fileSize: binding.expectedBytes,
    pieceSize: props.piece_size,
    ...(props.tailPaddingBytes === undefined ? {} : { tailPaddingBytes: props.tailPaddingBytes }),
    pieceHashes: Object.freeze(pieces.hashes),
  });
  try {
    if (fingerprintPreparationLayout(layout) !== binding.layoutFingerprint) return undefined;
  } catch {
    /* log: n/a — malformed upstream layout is an unconfirmed observation. */ return undefined;
  }
  return Object.freeze({
    binding: Object.freeze({ ...binding }),
    observedAtMs: proof.observedAtMs,
    phase,
    downloadLimitBytesPerSecond: limit,
    vpnReady: proof.vpnReady,
    ratePolicyEnforced: proof.ratePolicyEnforced,
    sequential: info.seq_dl,
    layout,
    completedPieces: Object.freeze(pieces.completed),
  });
}

/**
 * Serial control of already registered owned jobs. A POST receipt is never proof: verify
 * actual pause/rate/start state. Uncertain writes latch the whole client until externally
 * fenced recovery; an empty lookup or expired local timeout cannot authorize a later start.
 */
export class QbittorrentControl {
  private readonly client: QbittorrentClientIdentity;
  private readonly abort = new AbortController();
  private active: Promise<QbittorrentControlResult> | undefined;
  private recoveryRequired = false;
  private writePending = false;

  constructor(
    private readonly transport: QbittorrentControlTransport,
    client: QbittorrentClientIdentity,
    private readonly logger: Pick<FastifyBaseLogger, 'warn'>,
    private readonly now: () => number = Date.now,
    private readonly wait: (ms: number, signal: AbortSignal) => Promise<void> = waitFor,
    private readonly timeoutMs = 10_000,
  ) {
    if (
      !IDENTITY_KEYS.every(
        (key) =>
          typeof client[key] === 'string' &&
          client[key].length > 0 &&
          client[key].length <= 128 &&
          !hasControlChar(client[key]),
      ) ||
      !Number.isSafeInteger(timeoutMs) ||
      timeoutMs < 1 ||
      timeoutMs > 60_000
    )
      throw new RangeError('Invalid qBittorrent control authority');
    this.client = Object.freeze({ ...client });
  }

  observe(binding: QbittorrentBinding, caller?: AbortSignal): Promise<QbittorrentControlResult> {
    validBinding(binding);
    const owned = Object.freeze({ ...binding });
    return this.run(async (signal) => {
      const observed = await this.read(owned, signal);
      return observed ? { state: 'confirmed', observation: observed } : { state: 'unavailable' };
    }, caller);
  }

  apply(
    binding: QbittorrentBinding,
    desired: { readonly running: boolean; readonly downloadLimitBytesPerSecond: number },
    caller?: AbortSignal,
  ): Promise<QbittorrentControlResult> {
    validBinding(binding);
    if (
      typeof desired.running !== 'boolean' ||
      !Number.isSafeInteger(desired.downloadLimitBytesPerSecond) ||
      desired.downloadLimitBytesPerSecond < 0 ||
      (desired.running && desired.downloadLimitBytesPerSecond === 0)
    )
      throw new RangeError('Invalid qBittorrent rate grant');
    const owned = Object.freeze({ ...binding });
    const command = Object.freeze({ ...desired });
    return this.run(async (signal) => {
      const observed = await this.read(owned, signal);
      if (!observed) return { state: 'unavailable' };
      if (command.running)
        return this.start(owned, observed, command.downloadLimitBytesPerSecond, signal);
      const paused = await this.pause(owned, observed, signal);
      return paused ? this.confirm(paused) : this.unconfirmed();
    }, caller);
  }

  /** Admits a run only on proven authority, first pausing a transfer above its new grant. */
  private async start(
    owned: QbittorrentBinding,
    first: QbittorrentObservation,
    grant: number,
    signal: AbortSignal,
  ): Promise<QbittorrentControlResult> {
    if (!admissible(first)) {
      if (first.phase === 'running' && !(await this.pause(owned, first, signal)))
        return this.unconfirmed();
      return this.inadmissible(first);
    }
    // The Web API uses a signed integer rate; clamping can only reduce the scheduler grant.
    const limit = Math.min(grant, 2_147_483_647);
    let observed: QbittorrentObservation | undefined = first;
    if (observed.phase === 'running' && !withinGrant(observed, limit)) {
      observed = await this.pause(owned, observed, signal);
      if (!observed) return this.unconfirmed();
    }
    // The pause readback is a new authority observation; it can withdraw admission.
    if (!admissible(observed)) return this.inadmissible(observed);
    return this.converge(owned, observed, limit, signal);
  }

  /** Reaches the exact rate, then the running state, each proven by a readback. */
  private async converge(
    owned: QbittorrentBinding,
    first: QbittorrentObservation,
    limit: number,
    signal: AbortSignal,
  ): Promise<QbittorrentControlResult> {
    let observed: QbittorrentObservation | undefined = first;
    if (observed.downloadLimitBytesPerSecond !== limit) {
      await this.post('/api/v2/torrents/setDownloadLimit', owned, signal, String(limit));
      // An older lower cap cannot acknowledge a still-pending increase. Require the exact
      // requested transition before any later control can rely on its finality.
      observed = await this.poll(
        owned,
        signal,
        (value) => value.downloadLimitBytesPerSecond === limit,
      );
      if (!observed) return this.unconfirmed();
    }
    if (!admissible(observed)) return this.refuseRun(owned, observed, signal);
    if (observed.phase !== 'running') {
      await this.post('/api/v2/torrents/start', owned, signal);
      observed = await this.poll(owned, signal, (value) => value.phase === 'running');
      if (!observed) return this.unconfirmed();
    }
    if (!qualified(observed) || !withinGrant(observed, limit))
      return this.refuseRun(owned, observed, signal);
    return this.confirm(observed);
  }

  /** Wait for current private IO without withdrawing the channel or granting remote finality. */
  async waitForIdle(): Promise<void> {
    try {
      await this.active;
    } catch {
      // log: n/a — the public operation already records uncertainty; this only retains local lifetime.
    }
  }

  /** Fences this control channel and drains its IO; this is never transfer-removal proof. */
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
        // log: n/a — `false` reports an unconfirmed drain to the caller
        return false;
      }
    }
    return !this.active && !this.recoveryRequired;
  }

  private confirm(observation: QbittorrentObservation): QbittorrentControlResult {
    this.writePending = false;
    return { state: 'confirmed', observation };
  }
  /** Settled refusal of a run: no write is left uncertain. */
  private inadmissible(observed: QbittorrentObservation): QbittorrentControlResult {
    this.writePending = false;
    return { state: observed.vpnReady ? 'unsupported' : 'vpn_unavailable' };
  }
  private unconfirmed(): QbittorrentControlResult {
    if (this.writePending) this.recoveryRequired = true;
    return { state: 'unconfirmed' };
  }
  private async refuseRun(
    binding: QbittorrentBinding,
    observed: QbittorrentObservation,
    signal: AbortSignal,
  ): Promise<QbittorrentControlResult> {
    // Compensate only while exact ownership remains proven. An uncertain stop stays
    // fenced; the transport must independently withdraw clients whose proof disappears.
    if (observed.phase === 'running') await this.pause(binding, observed, signal);
    return this.unconfirmed();
  }
  private async read(
    binding: QbittorrentBinding,
    signal: AbortSignal,
  ): Promise<QbittorrentObservation | undefined> {
    signal.throwIfAborted();
    const raw = await this.transport.read(binding, signal);
    signal.throwIfAborted();
    return raw ? observeQbittorrentTransfer(binding, this.client, raw, this.now()) : undefined;
  }
  private async post(
    path: QbittorrentCommand['path'],
    binding: QbittorrentBinding,
    signal: AbortSignal,
    limit?: string,
  ): Promise<void> {
    signal.throwIfAborted();
    this.writePending = true;
    await this.transport.post(
      Object.freeze({
        path,
        binding,
        client: this.client,
        fields: Object.freeze({
          hashes: binding.upstreamReference,
          ...(limit === undefined ? {} : { limit }),
        }),
      }),
      signal,
    );
    signal.throwIfAborted();
  }
  private async poll(
    binding: QbittorrentBinding,
    signal: AbortSignal,
    accepts: (value: QbittorrentObservation) => boolean,
  ): Promise<QbittorrentObservation | undefined> {
    for (let attempt = 0; attempt < 5; attempt += 1) {
      const observed = await this.read(binding, signal);
      if (!observed) return undefined;
      if (accepts(observed)) return observed;
      // Sequential on purpose: each readback follows the delay after the previous one.
      if (attempt < 4) await this.wait(100, signal); // NOSONAR
    }
    return undefined;
  }
  private async pause(
    binding: QbittorrentBinding,
    observed: QbittorrentObservation,
    signal: AbortSignal,
  ): Promise<QbittorrentObservation | undefined> {
    if (observed.phase !== 'running') return observed;
    await this.post('/api/v2/torrents/stop', binding, signal);
    return this.poll(
      binding,
      signal,
      (value) => value.phase === 'paused' || value.phase === 'failed',
    );
  }
  private async run(
    use: (signal: AbortSignal) => Promise<QbittorrentControlResult>,
    caller?: AbortSignal,
  ): Promise<QbittorrentControlResult> {
    if (this.abort.signal.aborted) return { state: 'stopped' };
    if (this.recoveryRequired) return { state: 'recovery_required' };
    if (this.active) return { state: 'busy' };
    const signal = AbortSignal.any([
      this.abort.signal,
      AbortSignal.timeout(this.timeoutMs),
      ...(caller ? [caller] : []),
    ]);
    const operation = use(signal)
      .catch((error: unknown) => {
        // Fence uncertain writes before releasing the slot, including the microtask gap
        // before the bounded public response observes this rejection.
        if (this.writePending) this.recoveryRequired = true;
        throw error;
      })
      .finally(() => {
        this.active = undefined;
      });
    this.active = operation;
    try {
      return await this.bounded(operation, signal);
    } catch {
      if (this.writePending) this.recoveryRequired = true;
      this.logger.warn(
        { event: 'retrieval.qbittorrent.control_unconfirmed' },
        'Private transfer control remains unconfirmed',
      );
      return { state: 'unconfirmed' };
    }
  }
  private async bounded<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
    let cancel: () => void = () => undefined;
    const cancelled = new Promise<never>((_resolve, reject) => {
      cancel = () => reject(new Error('Private transfer control cancelled'));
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
