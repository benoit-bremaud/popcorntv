import { pipeline } from 'node:stream/promises';
import { Writable } from 'node:stream';
import type { VerifiedSessionSource } from './session-manager.js';
import type { RetrievalCache } from '../retrieval/cache.js';
import type { CacheFiles } from '../retrieval/cache-files.js';
import type { CacheRepository } from '../retrieval/cache-repository.js';
import {
  createVerifiedPreparationReader,
  fingerprintPreparationLayout,
} from '../retrieval/verified-ranges.js';
import type {
  PreparationPieceLayout,
  PreparationPieceReader,
} from '../retrieval/verified-ranges.js';
import type { TranscodeInput } from './transcoder.js';
import { verifiedPreparationStream } from './verified-preparation-stream.js';
import type { VerifiedStreamOptions } from './verified-preparation-stream.js';

/** Trusted playback admission only; the HTTP caller never supplies layout, generation or byte counts. */
export interface VerifiedGenerationAdmission {
  readonly generationId: string;
  readonly attemptId: string;
  readonly layout: PreparationPieceLayout;
  /** Fresh startBufferTarget output, rounded up by the admitted-media service. */
  readonly startBufferBytes: number;
  readonly usage?: 'playback' | 'operation';
}

/** Missing readiness is distinct from media EOF and from a failed descriptor/hash operation. */
export class VerifiedStartBufferPending extends Error {
  constructor() {
    super('Verified start buffer pending');
    this.name = 'VerifiedStartBufferPending';
  }
}

const DEFAULT_WAIT = Object.freeze({ pieceTimeoutMs: 30_000, pollMs: 200 });

/**
 * One-shot internal decoder input. The caller must authorize the account/profile, admitted media
 * and progressive MP4 profile before opening a session. This layer binds bytes to the immutable
 * generation/layout, pins allocation, rechecks readiness and hashes every returned piece again.
 * It never opens a browser-supplied path or treats old ledger coverage as read permission.
 */
export function createVerifiedGenerationInput(
  deps: {
    readonly cache: Pick<RetrievalCache, 'isCurrent' | 'pin' | 'unpin'>;
    readonly repository: Pick<CacheRepository, 'list'>;
    readonly files: Pick<CacheFiles, 'read'>;
  },
  admission: VerifiedGenerationAdmission,
  options: Omit<VerifiedStreamOptions, 'signal'> = DEFAULT_WAIT,
): TranscodeInput {
  const { generationId, attemptId, startBufferBytes } = admission;
  const layout = Object.freeze({
    ...admission.layout,
    pieceHashes: Object.freeze([...admission.layout.pieceHashes]),
  });
  const fingerprint = fingerprintPreparationLayout(layout);
  if (
    !Number.isSafeInteger(startBufferBytes) ||
    startBufferBytes < 1 ||
    startBufferBytes > layout.fileSize
  )
    throw new RangeError('Invalid verified startup window');
  const wait = Object.freeze({ ...options });
  let used = false;
  return async (destination, signal) => {
    if (used) throw new Error('Verified input already consumed');
    used = true;
    signal.throwIfAborted();
    const row = deps.repository.list().find((candidate) => candidate.id === generationId);
    if (
      !deps.cache.isCurrent() ||
      !row?.cacheObject ||
      row.attemptId !== attemptId ||
      row.layoutFingerprint !== fingerprint ||
      row.expectedBytes !== layout.fileSize
    )
      throw new Error('Verified generation unavailable');
    const pin = deps.cache.pin(generationId, admission.usage ?? 'playback');
    if (pin === undefined) throw new Error('Verified generation could not be pinned');
    let failure: { readonly error: unknown } | undefined;
    try {
      await deps.files.read(generationId, row.cacheObject, async (file) => {
        const abort = new AbortController();
        const bounded = AbortSignal.any([signal, abort.signal]);
        const check = () => {
          bounded.throwIfAborted();
          if (!deps.cache.isCurrent()) throw new Error('Verified generation fenced');
        };
        const guarded: PreparationPieceReader = {
          async read(buffer, offset, length, position) {
            check();
            const result = await file.read(buffer, offset, length, position);
            check();
            return result;
          },
        };
        const reader = createVerifiedPreparationReader(layout);
        // Readiness retains at most one piece. Delivery rereads and verifies private buffers,
        // so writes between readiness and decoding can never redirect unchecked bytes.
        for (let index = 0; index < Math.ceil(startBufferBytes / reader.pieceSize); index += 1) {
          const piece = await reader.read(guarded, index, bounded); // NOSONAR — Verify one piece at a time to bound memory and stop at the first gap.
          if (piece === undefined) throw new VerifiedStartBufferPending();
        }
        check();
        const source = verifiedPreparationStream(guarded, layout, { ...wait, signal: bounded });
        const output = new Writable({
          write(chunk: Buffer, encoding, done) {
            try {
              check();
              destination.write(chunk, encoding, done);
            } catch {
              // log: n/a — the failure is handed to the stream callback or kept in `failure`
              done(new Error('Verified generation unavailable at delivery'));
            }
          },
          final(done) {
            try {
              check();
              destination.end(done);
            } catch {
              // log: n/a — the failure is handed to the stream callback or kept in `failure`
              done(new Error('Verified generation unavailable at EOF'));
            }
          },
          destroy(error, done) {
            if (error) {
              abort.abort();
              destination.destroy(error);
            }
            done(error);
          },
        });
        const failed = (error: Error) => {
          output.destroy(error);
        };
        destination.on('error', failed);
        try {
          await pipeline(source, output, { signal: bounded });
        } finally {
          abort.abort();
          // A destination failure may reject before its source's pending read has unwound.
          try {
            await source.return();
          } finally {
            destination.off('error', failed);
          }
        }
      });
    } catch (error) {
      // log: n/a — the failure is handed to the stream callback or kept in `failure`
      failure = { error };
    }
    // CacheFiles closes its descriptor before resolving. Even aborted/hung reads retain
    // the pin until they settle; cancellation alone never proves resource release.
    if (!deps.cache.unpin(generationId, pin))
      throw new Error('Verified reader release unconfirmed');
    if (failure) throw failure.error;
  };
}

/** Hold a separate playback lease through player close, even if FFmpeg consumes all bytes early. */
export function createVerifiedGenerationSource(
  deps: Parameters<typeof createVerifiedGenerationInput>[0],
  admission: VerifiedGenerationAdmission,
  options?: Omit<VerifiedStreamOptions, 'signal'>,
): VerifiedSessionSource {
  const feed = createVerifiedGenerationInput(deps, admission, options);
  const { generationId } = admission;
  const pin = deps.cache.pin(generationId);
  if (pin === undefined) throw new Error('Verified playback could not be pinned');
  let released = false;
  return {
    feed,
    release() {
      if (released) return;
      if (!deps.cache.unpin(generationId, pin))
        throw new Error('Verified playback release unconfirmed');
      released = true;
    },
  };
}
