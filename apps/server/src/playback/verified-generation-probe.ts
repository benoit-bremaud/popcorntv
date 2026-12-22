import type { ProbeResult } from '../library/ffprobe.js';
import type { RetrievalCache } from '../retrieval/cache.js';
import type { CacheFiles, CacheFileIdentity } from '../retrieval/cache-files.js';
import type { CacheRepository } from '../retrieval/cache-repository.js';
import {
  createVerifiedPreparationReader,
  fingerprintPreparationLayout,
  MAX_PREPARATION_PIECES,
} from '../retrieval/verified-ranges.js';
import type { PreparationPieceLayout } from '../retrieval/verified-ranges.js';
import type { RetrievedMovieBinding } from './retrieved-movie-repository.js';
import { MAX_PROBE_PREFIX_BYTES } from './verified-ffprobe.js';
import type { VerifiedPrefixProbe } from './verified-ffprobe.js';

/** Conservative first-profile box framing, not a codec/encryption or full-file validity proof. */
export function frontIndexedMp4Prefix(bytes: Buffer): boolean {
  if (bytes.length > MAX_PROBE_PREFIX_BYTES) return false;
  let offset = 0;
  let boxes = 0;
  let typed = false;
  while (offset + 8 <= bytes.length && boxes++ < 4096) {
    let size = bytes.readUInt32BE(offset);
    const type = bytes.toString('latin1', offset + 4, offset + 8);
    let header = 8;
    if (size === 1) {
      if (offset + 16 > bytes.length) return false;
      const wide = bytes.readBigUInt64BE(offset + 8);
      if (wide > BigInt(Number.MAX_SAFE_INTEGER)) return false;
      size = Number(wide);
      header = 16;
    }
    // A prefix ending here is not logical media EOF: size=0 cannot use bytes.length.
    if (size < header || size > bytes.length - offset) return false;
    if (offset === 0) {
      if (
        type !== 'ftyp' ||
        size < header + 8 ||
        !['isom', 'iso2', 'mp41', 'mp42', 'avc1'].includes(
          bytes.toString('latin1', header, header + 4),
        )
      )
        return false;
      typed = true;
    } else if (type === 'ftyp') return false;
    if (type === 'mdat') return false;
    if (type === 'moov') return typed && size > header;
    offset += size;
  }
  return false;
}

export interface VerifiedMovieMetadata extends RetrievedMovieBinding, ProbeResult {
  readonly verifiedPrefixBytes: number;
}

function sameFile(left: CacheFileIdentity | null, right: CacheFileIdentity): boolean {
  return (
    left !== null &&
    (['device', 'inode', 'birthtimeNs', 'directoryInode', 'directoryBirthtimeNs'] as const).every(
      (key) => left[key] === right[key],
    )
  );
}

/** One pinned, descriptor-bound prefix inspection at a time; missing hashes never become input. */
export class VerifiedGenerationProber {
  private active = false;
  constructor(
    private readonly deps: {
      readonly cache: Pick<RetrievalCache, 'isCurrent' | 'pin' | 'unpin'>;
      readonly repository: Pick<CacheRepository, 'list'>;
      readonly files: Pick<CacheFiles, 'read'>;
    },
    private readonly probe: VerifiedPrefixProbe,
  ) {}

  async inspect(
    binding: RetrievedMovieBinding,
    layout: PreparationPieceLayout,
    caller: AbortSignal,
  ): Promise<VerifiedMovieMetadata | undefined> {
    if (this.active) throw new Error('Verified media probe busy');
    if (!Array.isArray(layout.pieceHashes) || layout.pieceHashes.length > MAX_PREPARATION_PIECES)
      throw new RangeError('Invalid probe layout budget');
    const owned = Object.freeze({ ...binding });
    const captured = Object.freeze({
      ...layout,
      pieceHashes: Object.freeze([...layout.pieceHashes]),
    });
    const fingerprint = fingerprintPreparationLayout(captured);
    if (fingerprint !== owned.layoutFingerprint || captured.fileSize !== owned.fileSize)
      throw new Error('Probe layout mismatch');
    const row = this.deps.repository
      .list()
      .find((candidate) => candidate.id === owned.generationId);
    if (!row?.cacheObject) throw new Error('Owned probe generation missing');
    const identity = Object.freeze({ ...row.cacheObject });
    const signal = AbortSignal.any([caller, AbortSignal.timeout(30_000)]);
    const check = () => {
      signal.throwIfAborted();
      const current = this.deps.repository
        .list()
        .find((candidate) => candidate.id === owned.generationId);
      if (
        !this.deps.cache.isCurrent() ||
        !current ||
        current.attemptId !== owned.attemptId ||
        current.backend !== owned.backend ||
        current.upstreamReference !== owned.upstreamReference ||
        current.sourceId !== owned.sourceId ||
        current.layoutFingerprint !== fingerprint ||
        current.expectedBytes !== owned.fileSize ||
        !sameFile(current.cacheObject, identity)
      )
        throw new Error('Owned probe generation changed');
    };
    check();
    const pin = this.deps.cache.pin(owned.generationId, 'operation');
    if (pin === undefined) throw new Error('Owned probe pin unavailable');
    this.active = true;
    let outcome:
      { readonly value: VerifiedMovieMetadata | undefined } | { readonly error: unknown };
    try {
      const value = await this.deps.files.read(owned.generationId, identity, async (file) => {
        const reader = createVerifiedPreparationReader(captured);
        const budget = Math.min(MAX_PROBE_PREFIX_BYTES, captured.fileSize);
        const prefix = Buffer.alloc(budget);
        let length = 0;
        for (let index = 0; index < reader.pieceCount && length < budget; index++) {
          check();
          const bytes = await reader.read(file, index, signal);
          check();
          if (!bytes) break;
          length += bytes.copy(prefix, length, 0, Math.min(bytes.length, budget - length));
        }
        const available = prefix.subarray(0, length);
        if (!frontIndexedMp4Prefix(available)) return undefined;
        check();
        const metadata = await this.probe(available, signal);
        check();
        return {
          ...owned,
          durationSec: metadata.durationSec,
          streams: metadata.streams.map((stream) => Object.freeze({ ...stream })),
          verifiedPrefixBytes: length,
        };
      });
      outcome = { value };
    } catch (error) {
      // log: n/a — the error is kept in `outcome` and rethrown once the pin is released
      outcome = { error };
    }
    // Descriptor and process drain precede release, including abort/failed prefix/probe paths.
    const released = this.deps.cache.unpin(owned.generationId, pin);
    if (!released) throw new Error('Owned probe pin release unconfirmed');
    this.active = false;
    if ('error' in outcome) throw outcome.error;
    return outcome.value;
  }
}
