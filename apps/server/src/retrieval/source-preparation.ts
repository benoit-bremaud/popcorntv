import type { FastifyBaseLogger } from 'fastify';
import type { SourceSearchRepository } from '../discover/source-search-repository.js';
import type { SourceCandidate } from '../discover/source-search.js';
import type {
  QbittorrentRegistration,
  StoppedRegistrationResult,
} from './qbittorrent-registration.js';
import type { RegistrationRepository } from './registration-repository.js';
import type { MovieRetrievalTargetRepository } from './target-repository.js';

export interface MetainfoSelection extends SourceCandidate {
  readonly targetId: string;
  readonly tmdbId: number;
  readonly sourceId: string;
}

/** Qualified private VPN boundary; check canFetch immediately before source IO after proofs. */
export type SelectedMetainfoReader = ((
  selection: MetainfoSelection,
  canFetch: () => boolean,
  signal: AbortSignal,
) => Promise<Uint8Array | undefined>) & {
  readonly supports?: (candidate: SourceCandidate) => boolean;
};

export type SourcePreparationResult =
  | StoppedRegistrationResult
  | {
      readonly state: 'no_candidate' | 'unavailable';
    };

function valid(candidate: SourceCandidate): boolean {
  return (
    typeof candidate.reference === 'string' &&
    /^[a-f0-9]{40}$/.test(candidate.reference) &&
    Number.isSafeInteger(candidate.indexerId) &&
    candidate.indexerId > 0 &&
    candidate.indexerId <= 2_147_483_647 &&
    Number.isSafeInteger(candidate.expectedBytes) &&
    candidate.expectedBytes > 0 &&
    Number.isSafeInteger(candidate.seeders) &&
    candidate.seeders > 0 &&
    (candidate.originalLanguage === null ||
      (typeof candidate.originalLanguage === 'string' &&
        /^[a-z]{2,3}$/.test(candidate.originalLanguage)))
  );
}

/** Best seeded first, with a deterministic order between equals. */
function preferred(candidates: readonly SourceCandidate[]): SourceCandidate[] {
  return [...candidates].sort(
    (a, b) =>
      b.seeders - a.seeders || a.reference.localeCompare(b.reference) || a.indexerId - b.indexerId,
  );
}

/** Join existing durable search/registration state without granting cache or a transfer start. */
export class MovieSourcePreparation {
  private readonly abort = new AbortController();
  private active: Promise<SourcePreparationResult> | undefined;

  constructor(
    private readonly sources: Pick<SourceSearchRepository, 'candidates'>,
    private readonly targets: Pick<MovieRetrievalTargetRepository, 'findMovie'>,
    private readonly repository: RegistrationRepository,
    private readonly registration: QbittorrentRegistration,
    private readonly read: SelectedMetainfoReader,
    private readonly logger: Pick<FastifyBaseLogger, 'warn'>,
    private readonly timeoutMs = 30_000,
  ) {
    if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 60_000)
      throw new RangeError('Invalid source preparation timeout');
  }

  prepare(
    targetId: string,
    tmdbId: number,
    caller?: AbortSignal,
  ): Promise<SourcePreparationResult> {
    if (this.abort.signal.aborted) return Promise.resolve({ state: 'stopped' });
    if (this.active) return Promise.resolve({ state: 'busy' });
    const signal = AbortSignal.any([
      this.abort.signal,
      AbortSignal.timeout(this.timeoutMs),
      ...(caller ? [caller] : []),
    ]);
    const operation = this.work(targetId, tmdbId, signal).finally(() => {
      this.active = undefined;
    });
    this.active = operation;
    return this.result(operation, signal);
  }

  private candidates(tmdbId: number): readonly SourceCandidate[] {
    const candidates = this.sources.candidates(tmdbId);
    if (!Array.isArray(candidates) || candidates.length > 100) return [];
    return candidates
      .filter(valid)
      .filter((candidate) => this.read.supports?.(candidate) ?? true)
      .map((candidate) =>
        Object.freeze({
          reference: candidate.reference,
          indexerId: candidate.indexerId,
          expectedBytes: candidate.expectedBytes,
          seeders: candidate.seeders,
          originalLanguage: candidate.originalLanguage,
        }),
      );
  }

  private current(selection: MetainfoSelection, signal: AbortSignal): boolean {
    return (
      !signal.aborted &&
      this.registration.canPrepareSource() &&
      this.targets.findMovie(selection.tmdbId) === selection.targetId &&
      this.repository.canPrepare(selection.targetId) &&
      this.repository.findTarget(selection.targetId) === undefined &&
      this.candidates(selection.tmdbId).some(
        (candidate) =>
          candidate.reference === selection.reference &&
          candidate.indexerId === selection.indexerId &&
          candidate.expectedBytes === selection.expectedBytes,
      )
    );
  }

  /** Answers without reading any source: refusals, a busy channel or an existing registration. */
  private settled(
    targetId: string,
    tmdbId: number,
    signal: AbortSignal,
  ): SourcePreparationResult | Promise<SourcePreparationResult> | undefined {
    if (
      !Number.isSafeInteger(tmdbId) ||
      tmdbId < 1 ||
      tmdbId > 2_147_483_647 ||
      this.targets.findMovie(tmdbId) !== targetId
    )
      return { state: 'refused' };
    const existing = this.repository.findTarget(targetId);
    if (existing) return this.registration.reconcile(existing.attemptId, signal);
    if (!this.registration.canPrepareSource()) return { state: 'busy' };
    if (!this.repository.canPrepare(targetId)) return { state: 'refused' };
    return undefined;
  }

  /** Rechecks authority after the read: another claim, a withdrawn selection or a bad size. */
  private interrupted(
    selection: MetainfoSelection,
    raw: Uint8Array | undefined,
    signal: AbortSignal,
  ): SourcePreparationResult | Promise<SourcePreparationResult> | undefined {
    const claimed = this.repository.findTarget(selection.targetId);
    if (claimed) return this.registration.reconcile(claimed.attemptId, signal);
    if (!this.current(selection, signal)) return { state: 'refused' };
    if (raw && (raw.byteLength < 1 || raw.byteLength > 2 * 1024 * 1024))
      return { state: 'unavailable' };
    return undefined;
  }

  private async work(
    targetId: string,
    tmdbId: number,
    signal: AbortSignal,
  ): Promise<SourcePreparationResult> {
    signal.throwIfAborted();
    const settled = this.settled(targetId, tmdbId, signal);
    if (settled) return settled;
    const candidates = preferred(this.candidates(tmdbId));
    if (!candidates.length) return { state: 'no_candidate' };
    let inadmissible = false;
    for (const candidate of candidates.slice(0, 3)) {
      const selection = Object.freeze({
        ...candidate,
        targetId,
        tmdbId,
        sourceId: `prowlarr:${candidate.indexerId}:${candidate.reference}`,
      });
      let reading = true;
      const canFetch = () => reading && this.current(selection, signal);
      if (!canFetch()) return { state: 'refused' };
      let raw: Uint8Array | undefined;
      try {
        raw = await this.read(selection, canFetch, signal);
      } finally {
        reading = false;
      }
      signal.throwIfAborted();
      const interrupted = this.interrupted(selection, raw, signal);
      if (interrupted) return interrupted;
      if (!raw) continue;
      const submitted = await this.registration.submit(
        {
          targetId,
          sourceId: selection.sourceId,
          reference: selection.reference,
          expectedBytes: selection.expectedBytes,
          metainfo: new Uint8Array(raw),
        },
        signal,
      );
      // A refusal before any claim leaves nothing durable, so the next candidate may be tried.
      if (submitted.state === 'inadmissible') {
        inadmissible = true;
        continue;
      }
      return submitted;
    }
    return { state: inadmissible ? 'refused' : 'unavailable' };
  }

  private async result(
    operation: Promise<SourcePreparationResult>,
    signal: AbortSignal,
  ): Promise<SourcePreparationResult> {
    try {
      return await this.bounded(operation, signal);
    } catch {
      this.logger.warn(
        { event: 'retrieval.source_preparation.unconfirmed' },
        'Source preparation did not confirm',
      );
      return { state: 'unavailable' };
    }
  }

  /** Drain metadata plus the owned registration channel before application storage closes. */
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
        // log: n/a — only an actual drain timeout leaves this operation unconfirmed.
        return false;
      }
    }
    return this.registration.drain();
  }

  private async bounded<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
    let cancel: () => void = () => undefined;
    const cancelled = new Promise<never>((_resolve, reject) => {
      cancel = () => reject(new Error('Source preparation cancelled'));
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
