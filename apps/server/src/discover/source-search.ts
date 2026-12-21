import type { SourceSearchStatus } from '@popcorntv/shared';

/** Unadmitted source evidence for #437; metadata is not proof of file or audio contents. */
export interface SourceCandidate {
  readonly reference: string;
  readonly indexerId: number;
  readonly expectedBytes: number;
  readonly seeders: number;
  readonly originalLanguage: string | null;
  /** Private key-free Prowlarr proxy locator; never part of a public source response. */
  readonly metainfoPath?: string;
}

/** Persistence boundary: the coordinator does not depend on SQLite or its concrete adapter. */
export interface SourceSearchStore {
  /** Returns public freshness without source IO or source identities. */
  observe(tmdbId: number): SourceSearchStatus;
  /** Returns a fenced lease token or a still-fresh shared outcome. */
  claim(tmdbId: number): string | SourceSearchStatus;
  /** Obsolete or expired tokens must not overwrite a newer claimant's evidence. */
  finish(
    tmdbId: number,
    token: string,
    state: 'sources_found' | 'inconclusive' | 'unsupported' | 'stopped',
    candidates: readonly SourceCandidate[],
  ): SourceSearchStatus;
}

/** External read boundary, injected so verification never contacts a real indexer. */
export type MovieSourceReader = (
  tmdbId: number,
  signal: AbortSignal,
  onCandidates?: (candidates: readonly SourceCandidate[]) => void,
) => Promise<{
  readonly state: 'sources_found' | 'inconclusive' | 'unsupported';
  readonly candidates: readonly SourceCandidate[];
}>;

/** Bound the coordinator even if an injected dependency is waiting for another request's slot. */
async function untilAborted<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
  let cancel: () => void = () => undefined;
  const aborted = new Promise<never>((_resolve, reject) => {
    cancel = () => reject(new Error('source search cancelled'));
    signal.addEventListener('abort', cancel, { once: true });
    if (signal.aborted) cancel();
  });
  try {
    return await Promise.race([operation, aborted]);
  } finally {
    signal.removeEventListener('abort', cancel);
  }
}

/** Coalesces movie-sheet opens and serializes bounded read-only searches, without a timer. */
export class MovieSourceSearch {
  private readonly pending = new Map<number, Promise<SourceSearchStatus>>();
  private readonly abort = new AbortController();
  private tail: Promise<unknown> = Promise.resolve();

  constructor(
    private readonly repository: SourceSearchStore,
    private readonly read: MovieSourceReader,
    private readonly now: () => number = Date.now,
  ) {}

  /** Repeated opens share one operation, even across profiles; overflow never starts IO. */
  search(tmdbId: number): Promise<SourceSearchStatus> {
    if (this.abort.signal.aborted) return Promise.resolve(this.status('stopped'));
    if (!Number.isSafeInteger(tmdbId) || tmdbId < 1 || tmdbId > 2_147_483_647)
      return Promise.reject(new Error('invalid source search identity'));
    const existing = this.pending.get(tmdbId);
    if (existing) return existing;
    const observed = this.repository.observe(tmdbId);
    if (observed.state !== 'idle') return Promise.resolve(observed);
    if (this.pending.size >= 32) return Promise.resolve(this.status('busy', this.now() + 1000));
    const previous = this.tail;
    const signal = AbortSignal.any([this.abort.signal, AbortSignal.timeout(60_000)]);
    const operation = this.run(tmdbId, previous, signal).finally(() => this.pending.delete(tmdbId));
    this.pending.set(tmdbId, operation);
    // log: n/a — the HTTP route logs persistence failures; keep unrelated queued work runnable
    this.tail = Promise.all([previous, operation.catch(() => undefined)]);
    return operation;
  }

  /** Observation never searches a provider or returns source references. */
  observe(tmdbId: number): SourceSearchStatus {
    return this.repository.observe(tmdbId);
  }

  /** Abort current IO and drain queued requests before the application closes. */
  async stop(): Promise<void> {
    this.abort.abort();
    await this.tail;
  }

  private status(state: 'stopped' | 'busy', retryAtMs: number | null = null): SourceSearchStatus {
    return { state, candidateCount: 0, retryAtMs };
  }

  private async run(
    tmdbId: number,
    previous: Promise<unknown>,
    signal: AbortSignal,
  ): Promise<SourceSearchStatus> {
    try {
      await untilAborted(previous, signal);
      signal.throwIfAborted();
    } catch {
      // log: n/a — the HTTP route records the bounded queue outcome
      return this.abort.signal.aborted
        ? this.status('stopped')
        : this.status('busy', this.now() + 1000);
    }
    if (this.abort.signal.aborted) return this.status('stopped');
    const reservation = this.repository.claim(tmdbId);
    if (typeof reservation !== 'string') return reservation;
    let partial: readonly SourceCandidate[] = [];
    try {
      const answer = await untilAborted(
        this.read(tmdbId, signal, (candidates) => {
          if (!signal.aborted) partial = [...candidates];
        }),
        signal,
      );
      signal.throwIfAborted();
      return this.repository.finish(tmdbId, reservation, answer.state, answer.candidates);
    } catch {
      // log: n/a — the route logs the categorical outcome, never raw private dependency errors
      const stopped = this.abort.signal.aborted;
      const state = partial.length ? 'sources_found' : 'inconclusive';
      return this.repository.finish(
        tmdbId,
        reservation,
        stopped ? 'stopped' : state,
        stopped ? [] : partial,
      );
    }
  }
}
