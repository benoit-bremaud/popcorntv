import type { RateGrantRepository } from './rate-grant-repository.js';
import type { CacheGeneration, CacheRepository } from './cache-repository.js';
import type { RetrievalCache } from './cache.js';
import type {
  QbittorrentBinding,
  QbittorrentClientIdentity,
  QbittorrentControl,
  QbittorrentObservation,
} from './qbittorrent-control.js';
import type { RegistrationPlan, RegistrationRepository } from './registration-repository.js';
import type { SchedulerControl, SchedulerEngine, SchedulerObservation } from './scheduler.js';
import type { MovieSourcePreparation } from './source-preparation.js';
import type { MovieRetrievalTargetRepository } from './target-repository.js';
import { RETRIEVAL_PRIORITIES } from './scheduling-policy.js';

export interface MovieRetrievalEngineOptions {
  readonly client: QbittorrentClientIdentity;
  readonly sources: Pick<MovieSourcePreparation, 'prepare'>;
  readonly registrations: Pick<RegistrationRepository, 'find' | 'findTarget'>;
  readonly targets: Pick<MovieRetrievalTargetRepository, 'movieId'>;
  readonly repository: Pick<CacheRepository, 'list' | 'readonlyPayloads'>;
  readonly cache: Pick<
    RetrievalCache,
    'admit' | 'recover' | 'refresh' | 'isCurrent' | 'pin' | 'unpin' | 'touch' | 'retainWriter'
  >;
  readonly control: Pick<QbittorrentControl, 'observe' | 'apply' | 'waitForIdle'>;
  readonly grants?: Pick<
    RateGrantRepository,
    'publish' | 'settle' | 'renew' | 'reconcilePaused' | 'previousGrant'
  >;
  /** Excludes unknown/uncertain writers and jobs against independent private durable history. */
  readonly inventory: (
    bindings: readonly QbittorrentBinding[],
    signal: AbortSignal,
  ) => Promise<boolean>;
  /** Measured physical maximum, including allocation/metadata overhead, not logical size. */
  readonly physicalReservation: (plan: RegistrationPlan) => number;
  /** Retains the pin and qualifies exact stopped relocation plus guarded writable-view lifetime. */
  readonly relocate: (
    plan: RegistrationPlan,
    generation: CacheGeneration,
    signal: AbortSignal,
  ) => Promise<boolean>;
  /** Independently derived from verified media evidence, never provider telemetry. */
  readonly startupBytes: (
    binding: QbittorrentBinding,
    signal: AbortSignal,
  ) => Promise<number | undefined>;
}

function empty(targetId: string): SchedulerObservation {
  return {
    targetId,
    running: false,
    downloadLimitBytesPerSecond: 0,
    failure: 'source',
    complete: false,
    startBufferFull: false,
    favouriteThirdFull: false,
    searchComplete: false,
    readySeekOffsets: [],
  };
}

/** Serial composition of source, owned cache and observed client control; no native authority defaults. */
export class MovieRetrievalEngine implements SchedulerEngine {
  private active = false;
  private readonly client: QbittorrentClientIdentity;

  constructor(private readonly options: MovieRetrievalEngineOptions) {
    this.client = Object.freeze({ ...options.client });
  }

  private preparedId?: string;

  /** The native journal decides whether a transition is safe to resume after restart. */
  recover(): Promise<void> {
    return this.serial(() => this.recoverCache());
  }

  private async recoverCache(signal?: AbortSignal): Promise<void> {
    const { repository, cache } = this.options;
    const rows = repository.list();
    if (repository.readonlyPayloads) {
      if (rows.length > 1) throw new Error('Multiple film reservations');
      for (const row of rows) this.binding(row, true);
    }
    const result = await cache.recover(signal, async (row, bounded) => {
      const plan = this.options.registrations.find(row.attemptId);
      if (!plan) throw new Error('Recovered generation changed');
      const deadline = AbortSignal.any([bounded, AbortSignal.timeout(45_000)]);
      await this.stopPrevious(row, plan.targetId, deadline);
      await this.relocate(plan, row, deadline);
    });
    if (result.state !== 'reconciled') throw new Error('Movie cache recovery unconfirmed');
    this.preparedId = rows[0]?.id;
  }

  private async stopPrevious(
    row: CacheGeneration,
    targetId: string,
    signal: AbortSignal,
  ): Promise<void> {
    const { grants, control } = this.options;
    if (!grants) return;
    const token = grants.previousGrant(row, targetId);
    if (token === undefined) return;
    await this.pinned(row, async () => {
      const result = await control.apply(
        this.binding(row),
        { running: false, downloadLimitBytesPerSecond: 0 },
        signal,
      );
      signal.throwIfAborted();
      if (
        result.state !== 'confirmed' ||
        !grants.reconcilePaused(row, targetId, result.observation, token)
      )
        throw new Error('Previous transfer pause unconfirmed');
    });
  }

  inspect(signal: AbortSignal, stopping = false): ReturnType<SchedulerEngine['inspect']> {
    return this.serial(async () => {
      await this.inventory(signal, stopping);
      const jobs: SchedulerObservation[] = [];
      for (const row of this.options.repository.list()) {
        const binding = this.binding(row);
        const observe = async () => {
          const result = await this.options.control.observe(binding, signal);
          if (result.state !== 'confirmed')
            throw new Error('Owned transfer observation unavailable');
          if (this.options.grants && result.observation.phase === 'paused') {
            const target = this.options.registrations.find(row.attemptId)?.targetId;
            if (!target || !this.options.grants.reconcilePaused(row, target, result.observation))
              throw new Error('Paused rate grant reconciliation unavailable');
          }
          return this.progress(row, binding, result.observation, signal);
        };
        // One at a time on purpose: the private control channel serves a single operation.
        jobs.push(await this.pinned(row, observe)); // NOSONAR
      }
      await this.inventory(signal, stopping);
      return { complete: true as const, jobs };
    });
  }

  apply(
    controls: readonly SchedulerControl[],
    signal: AbortSignal,
  ): ReturnType<SchedulerEngine['apply']> {
    // Capture every scalar and offset before asynchronous boundaries, including caller mutation.
    if (!Array.isArray(controls) || controls.length > 512)
      throw new RangeError('Invalid engine control budget');
    const captured = controls.map((control) =>
      Object.freeze({ ...control, seekOffsets: Object.freeze([...control.seekOffsets]) }),
    );
    const tokens = new Set<string>();
    const targets = new Set<string>();
    for (const control of captured) {
      if (
        typeof control.token !== 'string' ||
        control.token.length < 1 ||
        control.token.length > 128 ||
        typeof control.targetId !== 'string' ||
        control.targetId.length < 1 ||
        control.targetId.length > 128 ||
        tokens.has(control.token) ||
        targets.has(control.targetId) ||
        typeof control.running !== 'boolean' ||
        !Object.hasOwn(RETRIEVAL_PRIORITIES, control.intent) ||
        !['complete', 'start_buffer', 'favourite_third', 'search'].includes(control.goal) ||
        !Number.isSafeInteger(control.downloadLimitBytesPerSecond) ||
        control.downloadLimitBytesPerSecond < 0 ||
        (control.running && control.downloadLimitBytesPerSecond === 0) ||
        control.seekOffsets.length > 64 ||
        control.seekOffsets.some((offset: number) => !Number.isSafeInteger(offset) || offset < 0) ||
        (control.lastSheetOpenedAt !== null &&
          (!Number.isSafeInteger(control.lastSheetOpenedAt) || control.lastSheetOpenedAt < 0))
      )
        throw new RangeError('Invalid engine control');
      tokens.add(control.token);
      targets.add(control.targetId);
    }
    return this.serial(async () => {
      await this.inventory(signal);
      const replies: Array<{ readonly token: string; readonly observation: SchedulerObservation }> =
        [];
      for (const control of captured) {
        signal.throwIfAborted();
        // In order on purpose: each control is proven by an inventory before the next one.
        replies.push({ token: control.token, observation: await this.applyOne(control, signal) }); // NOSONAR
        await this.inventory(signal); // NOSONAR
      }
      return replies;
    });
  }

  renew(controls: readonly SchedulerControl[], signal: AbortSignal): Promise<boolean> {
    return this.serial(() => {
      signal.throwIfAborted();
      if (!this.options.grants) return true;
      const rows = this.options.repository.list();
      const entries: Array<{ row: CacheGeneration; control: SchedulerControl }> = [];
      for (const control of controls) {
        if (!control.running || !this.supported(control)) return false;
        const row = rows.find(
          (candidate) =>
            this.options.registrations.find(candidate.attemptId)?.targetId === control.targetId,
        );
        if (!row) return false;
        this.binding(row);
        entries.push({ row, control });
      }
      return this.options.grants.renew(entries);
    });
  }

  private supported(control: SchedulerControl): boolean {
    return (
      ['prefetch', 'early_play', 'playback'].includes(control.intent) &&
      ['complete', 'start_buffer'].includes(control.goal) &&
      control.seekOffsets.every((offset) => offset === 0)
    );
  }

  private async applyOne(
    control: SchedulerControl,
    signal: AbortSignal,
  ): Promise<SchedulerObservation> {
    let row = this.options.repository
      .list()
      .find(
        (candidate) =>
          this.options.registrations.find(candidate.attemptId)?.targetId === control.targetId,
      );
    const supported = this.supported(control);
    if (!row && control.running && supported) row = await this.prepare(control, signal);
    signal.throwIfAborted();
    if (!row) return empty(control.targetId);
    const binding = this.binding(row);
    return this.pinned(row, async () => {
      if (!this.options.cache.touch(row.id, RETRIEVAL_PRIORITIES[control.intent], row.favourite))
        throw new Error('Owned generation changed');
      const requested = Object.freeze({ ...control, running: control.running && supported });
      if (this.options.grants) {
        const previous = await this.options.control.observe(binding, signal);
        signal.throwIfAborted();
        if (previous.state !== 'confirmed') throw new Error('Rate grant observation unavailable');
        const granted = this.options.grants.publish(row, requested, previous.observation);
        if (requested.running && !granted) throw new Error('Finite rate grant refused');
      }
      const result = await this.options.control.apply(
        binding,
        {
          running: control.running && supported,
          downloadLimitBytesPerSecond: control.downloadLimitBytesPerSecond,
        },
        signal,
      );
      signal.throwIfAborted();
      if (result.state !== 'confirmed') throw new Error('Owned transfer control unconfirmed');
      if (this.options.grants && !this.options.grants.settle(row, requested, result.observation))
        throw new Error('Finite rate grant reconciliation unavailable');
      const observation = await this.progress(row, binding, result.observation, signal);
      return supported ? observation : { ...observation, failure: 'source' as const };
    });
  }

  private async prepare(
    control: SchedulerControl,
    signal: AbortSignal,
  ): Promise<CacheGeneration | undefined> {
    const movieId = this.options.targets.movieId(control.targetId);
    if (movieId === undefined) return undefined;
    const prepared = await this.options.sources.prepare(control.targetId, movieId, signal);
    signal.throwIfAborted();
    if (prepared.state === 'no_candidate' || prepared.state === 'refused') return undefined;
    if (prepared.state !== 'accepted') throw new Error('Source registration remains unconfirmed');
    const plan = this.options.registrations.find(prepared.plan.attemptId);
    if (
      plan?.state !== 'accepted' ||
      plan.dispatchedAtMs === null ||
      plan.targetId !== control.targetId ||
      !(['installationId', 'clientId', 'namespaceId', 'storageId'] as const).every(
        (key) => plan[key] === this.client[key],
      )
    )
      throw new Error('Source acceptance changed');
    const reservedBytes = this.requiredBytes(plan);
    const admitted = await this.options.cache.admit(
      {
        attemptId: plan.attemptId,
        backend: 'qbittorrent',
        upstreamReference: plan.reference,
        sourceId: plan.sourceId,
        layoutFingerprint: plan.layoutFingerprint,
        expectedBytes: plan.expectedBytes,
        reservedBytes,
        priority: RETRIEVAL_PRIORITIES[control.intent],
      },
      control.intent === 'playback' ? 'playback' : 'prefetch',
      signal,
    );
    signal.throwIfAborted();
    if (admitted.state !== 'admitted') throw new Error('Physical cache admission unavailable');
    const row = admitted.generation;
    await this.relocate(plan, row, signal);
    this.preparedId = row.id;
    return row;
  }

  private async relocate(
    plan: RegistrationPlan,
    row: CacheGeneration,
    signal: AbortSignal,
  ): Promise<void> {
    signal.throwIfAborted();
    this.binding(row);
    await this.pinned(row, async () => {
      if (!(await this.options.relocate(Object.freeze({ ...plan }), row, signal)))
        throw new Error('Owned relocation or writable view unconfirmed');
      signal.throwIfAborted();
      this.binding(row);
    });
  }

  private requiredBytes(plan: RegistrationPlan): number {
    const reservedBytes = this.options.physicalReservation(Object.freeze({ ...plan }));
    if (!Number.isSafeInteger(reservedBytes) || reservedBytes < plan.expectedBytes)
      throw new RangeError('Invalid physical reservation');
    return reservedBytes;
  }

  private binding(row: CacheGeneration, recovering = false): QbittorrentBinding {
    const plan = this.options.registrations.find(row.attemptId);
    const current = this.options.repository.list().find((candidate) => candidate.id === row.id);
    if (
      !this.options.cache.isCurrent() ||
      !plan ||
      !(['installationId', 'clientId', 'namespaceId', 'storageId'] as const).every(
        (key) => plan[key] === this.client[key],
      ) ||
      plan.state !== 'accepted' ||
      plan.dispatchedAtMs === null ||
      !current ||
      (!recovering && (!current.cacheObject || !row.cacheObject)) ||
      current.attemptId !== row.attemptId ||
      !(
        ['device', 'inode', 'birthtimeNs', 'directoryInode', 'directoryBirthtimeNs'] as const
      ).every((key) => current.cacheObject?.[key] === row.cacheObject?.[key]) ||
      row.backend !== 'qbittorrent' ||
      current.backend !== row.backend ||
      plan.reference !== row.upstreamReference ||
      current.upstreamReference !== row.upstreamReference ||
      plan.sourceId !== row.sourceId ||
      current.sourceId !== row.sourceId ||
      plan.expectedBytes !== row.expectedBytes ||
      current.expectedBytes !== row.expectedBytes ||
      !Number.isSafeInteger(current.reservedBytes) ||
      current.reservedBytes !== row.reservedBytes ||
      current.reservedBytes < this.requiredBytes(plan) ||
      plan.layoutFingerprint !== row.layoutFingerprint ||
      current.layoutFingerprint !== row.layoutFingerprint ||
      this.options.registrations.findTarget(plan.targetId)?.attemptId !== plan.attemptId
    )
      throw new Error('Accepted generation identity unavailable');
    return Object.freeze({
      generationId: row.id,
      attemptId: row.attemptId,
      backend: row.backend,
      upstreamReference: row.upstreamReference,
      sourceId: row.sourceId,
      expectedBytes: row.expectedBytes,
      layoutFingerprint: row.layoutFingerprint,
    });
  }

  private async progress(
    row: CacheGeneration,
    binding: QbittorrentBinding,
    observed: QbittorrentObservation,
    signal: AbortSignal,
  ): Promise<SchedulerObservation> {
    signal.throwIfAborted();
    const plan = this.options.registrations.find(row.attemptId);
    if (!plan) throw new Error('Source acceptance unavailable');
    const base = {
      ...empty(plan.targetId),
      running: observed.phase === 'running',
      downloadLimitBytesPerSecond: observed.downloadLimitBytesPerSecond,
    };
    if (!observed.vpnReady) return { ...base, failure: 'vpn' };
    if (observed.phase === 'failed' || !observed.ratePolicyEnforced || !observed.sequential)
      return base;
    const refreshed = await this.options.cache.refresh(row.id, signal);
    signal.throwIfAborted();
    if (refreshed.state !== 'reconciled') throw new Error('Verified cache progress unavailable');
    const prefix = refreshed.ranges.find((range) => range.start === 0)?.end ?? 0;
    const startup = await this.options.startupBytes(binding, signal);
    signal.throwIfAborted();
    this.binding(row);
    const complete = prefix === row.expectedBytes;
    const startBufferFull =
      complete ||
      (Number.isSafeInteger(startup) &&
        startup !== undefined &&
        startup > 0 &&
        startup <= row.expectedBytes &&
        prefix >= startup);
    return {
      ...base,
      failure: null,
      complete,
      startBufferFull,
      favouriteThirdFull: prefix >= Math.ceil(row.expectedBytes / 3),
      searchComplete: true,
      readySeekOffsets: startBufferFull ? [0] : [],
    };
  }

  private async inventory(signal: AbortSignal, stopping = false): Promise<void> {
    signal.throwIfAborted();
    if (
      this.options.repository.readonlyPayloads &&
      this.options.repository.list().some((row) => !row.cacheObject || row.id !== this.preparedId)
    ) {
      if (stopping) throw new Error('Cannot prepare a film during shutdown');
      await this.recoverCache(signal);
    }
    const rows = this.options.repository.list();
    if (rows.length > 512 || !this.options.cache.isCurrent())
      throw new Error('Owned inventory unavailable');
    const bindings = Object.freeze(rows.map((row) => this.binding(row)));
    if (!(await this.options.inventory(bindings, signal)))
      throw new Error('Native inventory incomplete');
    signal.throwIfAborted();
    const current = this.options.repository.list();
    if (
      current.length !== rows.length ||
      current.some((row) => !bindings.some((binding) => binding.generationId === row.id))
    )
      throw new Error('Owned inventory changed');
    for (const row of rows) this.binding(row);
  }

  private async pinned<T>(row: CacheGeneration, work: () => Promise<T>): Promise<T> {
    this.binding(row);
    if (!this.options.cache.retainWriter(row.id))
      throw new Error('Owned writer barrier unavailable');
    const pin = this.options.cache.pin(row.id, 'operation');
    if (pin === undefined) throw new Error('Owned generation pin unavailable');
    let outcome: { readonly value: T } | { readonly error: unknown };
    try {
      outcome = { value: await work() };
    } catch (error) {
      // log: n/a — the error is kept in `outcome` and rethrown once the pin is released
      outcome = { error };
    }
    await this.options.control.waitForIdle();
    if (!this.options.cache.unpin(row.id, pin))
      throw new Error('Owned generation pin release unconfirmed');
    if ('error' in outcome) throw outcome.error;
    return outcome.value;
  }

  private async serial<T>(work: () => T | Promise<T>): Promise<T> {
    if (this.active) throw new Error('Source engine busy');
    this.active = true;
    try {
      return await work();
    } finally {
      this.active = false;
    }
  }
}
