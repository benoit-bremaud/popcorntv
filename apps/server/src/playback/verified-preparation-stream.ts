import { setTimeout as delay } from 'node:timers/promises';
import { createVerifiedPreparationReader } from '../retrieval/verified-ranges.js';
import type {
  PreparationPieceLayout,
  PreparationPieceReader,
} from '../retrieval/verified-ranges.js';

export interface VerifiedStreamClock {
  now(): number;
  wait(milliseconds: number, signal: AbortSignal): Promise<void>;
}

export interface VerifiedStreamOptions {
  readonly signal: AbortSignal;
  readonly pieceTimeoutMs: number;
  readonly pollMs: number;
  readonly clock?: VerifiedStreamClock;
}

const clock: VerifiedStreamClock = {
  now: () => performance.now(),
  wait: async (milliseconds, signal) => {
    await delay(milliseconds, undefined, { signal });
  },
};

/** Pending or corrupt bytes exceeded the bounded wait, so this is not a final media EOF. */
export class PreparationPieceTimeout extends Error {
  constructor() {
    super('Preparation piece wait timed out');
    this.name = 'PreparationPieceTimeout';
  }
}

/**
 * Sequential bytes for the first progressive profile. The caller must hold the
 * authorized owned-generation descriptor and its lease throughout consumption.
 * Each yielded buffer is the same private buffer that passed the v1 hash check.
 * The consumer controls backpressure by requesting the next piece. Breaking the
 * iteration creates no background poller. Only all verified bytes produce EOF.
 */
export async function* verifiedPreparationStream(
  file: PreparationPieceReader,
  layout: PreparationPieceLayout,
  options: VerifiedStreamOptions,
): AsyncGenerator<Buffer, void, undefined> {
  const { signal, pollMs, pieceTimeoutMs } = options;
  if (
    !Number.isFinite(pieceTimeoutMs) ||
    pieceTimeoutMs <= 0 ||
    pieceTimeoutMs > 60_000 ||
    !Number.isFinite(pollMs) ||
    pollMs <= 0 ||
    pollMs > pieceTimeoutMs
  )
    throw new RangeError('Invalid verified stream wait limits');
  signal.throwIfAborted();
  const reader = createVerifiedPreparationReader(layout);
  const time = options.clock ?? clock;
  for (let index = 0; index < reader.pieceCount; index += 1) {
    const deadline = time.now() + pieceTimeoutMs;
    let bytes = await reader.read(file, index, signal); // NOSONAR — Backpressure requires delivering pieces in order.
    while (bytes === undefined) {
      const remaining = deadline - time.now();
      if (remaining <= 0) throw new PreparationPieceTimeout();
      await time.wait(Math.min(pollMs, remaining), signal); // NOSONAR — Each retry must wait within the current piece deadline.
      bytes = await reader.read(file, index, signal); // NOSONAR — Recheck the same piece only after the wait.
    }
    if (time.now() > deadline) throw new PreparationPieceTimeout();
    yield bytes;
  }
  signal.throwIfAborted();
}
