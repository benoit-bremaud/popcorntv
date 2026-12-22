import { pipeline } from 'node:stream/promises';
import { startBufferTarget } from '@popcorntv/shared';
import type { FastifyBaseLogger } from 'fastify';
import type { TmdbClient } from '../metadata/tmdb-client.js';
import type { RetrievalCache } from '../retrieval/cache.js';
import type { CacheFiles, CacheFileIdentity } from '../retrieval/cache-files.js';
import type { CacheGeneration, CacheRepository } from '../retrieval/cache-repository.js';
import type { QbittorrentControl, QbittorrentBinding } from '../retrieval/qbittorrent-control.js';
import {
  createVerifiedPreparationReader,
  fingerprintPreparationLayout,
} from '../retrieval/verified-ranges.js';
import type {
  PreparationPieceLayout,
  PreparationPieceReader,
} from '../retrieval/verified-ranges.js';
import { clearMp4Profile } from './mp4-profile.js';
import type { ClearMp4Profile } from './mp4-profile.js';
import { createVerifiedGenerationInput } from './verified-generation-input.js';
import { VerifiedGenerationProber } from './verified-generation-probe.js';
import type { VerifiedPrefixProbe } from './verified-ffprobe.js';
import type { VerifiedCaptionExtractor } from './verified-caption-extractor.js';
import { normalizeRetrievedCaptions } from './retrieved-captions.js';
import type { RetrievedMovieBinding } from './retrieved-movie-repository.js';
import type { RetrievedMovieObservation } from './retrieved-movie-playback.js';

const FIRST_RETRY_MS = 5_000;
const MAX_RETRY_MS = 300_000;

interface Evidence {
  readonly binding: RetrievedMovieBinding;
  readonly identity: CacheFileIdentity;
  readonly epoch: string | null;
  readonly layout: PreparationPieceLayout;
  readonly duration: number;
  readonly originalLanguage: string | null;
  readonly streams: RetrievedMovieObservation['media']['streams'];
  readonly captions: string;
}
interface Options {
  readonly cache: Pick<RetrievalCache, 'isCurrent' | 'pin' | 'unpin'>;
  readonly repository: Pick<CacheRepository, 'list'>;
  readonly files: Pick<CacheFiles, 'read'>;
  readonly control: Pick<QbittorrentControl, 'observe' | 'waitForIdle'>;
  readonly metadata: Pick<TmdbClient, 'details'>;
  readonly probe: VerifiedPrefixProbe;
  readonly captions: VerifiedCaptionExtractor;
  readonly logger: Pick<FastifyBaseLogger, 'warn'>;
  readonly now?: () => number;
}

function sameIdentity(left: CacheFileIdentity | null, right: CacheFileIdentity): boolean {
  return (
    left !== null &&
    (['device', 'inode', 'birthtimeNs', 'directoryInode', 'directoryBirthtimeNs'] as const).every(
      (key) => left[key] === right[key],
    )
  );
}
function native(binding: RetrievedMovieBinding): QbittorrentBinding {
  return {
    attemptId: binding.attemptId,
    backend: binding.backend,
    expectedBytes: binding.fileSize,
    generationId: binding.generationId,
    layoutFingerprint: binding.layoutFingerprint,
    sourceId: binding.sourceId,
    upstreamReference: binding.upstreamReference,
  };
}

/** Read only tiny top-level headers through hashed pieces; mdat is subsequently consumed by the verified caption feeder. */
async function wholeMp4(
  file: PreparationPieceReader,
  layout: PreparationPieceLayout,
  signal: AbortSignal,
): Promise<boolean> {
  const reader = createVerifiedPreparationReader(layout);
  const cache = new Map<number, Buffer>();
  const exact = async (position: number, length: number): Promise<Buffer> => {
    const result = Buffer.alloc(length);
    for (let copied = 0; copied < length;) {
      signal.throwIfAborted();
      const index = Math.floor((position + copied) / reader.pieceSize);
      let piece = cache.get(index);
      if (!piece) {
        piece = await reader.read(file, index, signal); // NOSONAR — The verified piece determines how many header bytes remain.
        if (!piece) throw new Error('Unverified MP4 header');
        if (cache.size === 2) cache.delete(cache.keys().next().value ?? -1);
        cache.set(index, piece);
      }
      const offset = (position + copied) % reader.pieceSize;
      copied += piece.copy(
        result,
        copied,
        offset,
        Math.min(piece.length, offset + length - copied),
      );
    }
    return result;
  };
  async function headerAt(at: number) {
    const head = await exact(at, 8);
    const type = head.toString('latin1', 4, 8);
    let size = head.readUInt32BE();
    let header = 8;
    if (size === 1) {
      if (layout.fileSize - at < 16) return undefined;
      const wide = (await exact(at + 8, 8)).readBigUInt64BE();
      if (wide > BigInt(Number.MAX_SAFE_INTEGER)) return undefined;
      size = Number(wide);
      header = 16;
    } else if (size === 0 && type === 'mdat') size = layout.fileSize - at;
    if (size < header || size > layout.fileSize - at) return undefined;
    return { type, size };
  }
  function acceptBox(type: string, at: number): boolean {
    if (at === 0) {
      if (type !== 'ftyp') return false;
    } else if (type === 'moov') {
      if (++moov !== 1 || media) return false;
    } else if (type === 'mdat') {
      if (moov !== 1) return false;
      media++;
    } else if (!['free', 'skip', 'wide'].includes(type)) return false;
    return true;
  }
  let at = 0;
  let moov = 0;
  let media = 0;
  let boxes = 0;
  while (at < layout.fileSize) {
    if (++boxes > 4096 || layout.fileSize - at < 8) return false;
    const box = await headerAt(at); // NOSONAR — The current box determines the next header offset.
    if (!box || !acceptBox(box.type, at)) return false;
    at += box.size;
  }
  return moov === 1 && media >= 1;
}

/** Shared background media work avoids restarting a whole-file caption scan on each HTTP poll. */
export class CompletedMovieInspector {
  private readonly abort = new AbortController();
  private readonly retries = new Map<string, { at: number; complete: boolean; attempts: number }>();
  private active: Promise<void> | undefined;
  private readonly evidence = new Map<string, Evidence>();
  private readonly now: () => number;
  constructor(private readonly options: Options) {
    this.now = options.now ?? Date.now;
  }

  private row(binding: RetrievedMovieBinding, identity?: CacheFileIdentity): CacheGeneration {
    const row = this.options.repository.list().find((item) => item.id === binding.generationId);
    if (
      !this.options.cache.isCurrent() ||
      !row?.cacheObject ||
      row.reconciledEpoch === null ||
      row.attemptId !== binding.attemptId ||
      row.backend !== binding.backend ||
      row.upstreamReference !== binding.upstreamReference ||
      row.sourceId !== binding.sourceId ||
      row.layoutFingerprint !== binding.layoutFingerprint ||
      row.expectedBytes !== binding.fileSize ||
      (identity !== undefined && !sameIdentity(row.cacheObject, identity))
    )
      throw new Error('Movie generation changed');
    return row;
  }

  private currentEvidence(owned: RetrievedMovieBinding): Evidence | undefined {
    const row = this.row(owned);
    let stored = this.evidence.get(owned.generationId);
    if (
      stored &&
      (!sameIdentity(row.cacheObject, stored.identity) ||
        row.reconciledEpoch !== stored.epoch ||
        (
          [
            'tmdbId',
            'targetId',
            'generationId',
            'attemptId',
            'backend',
            'upstreamReference',
            'sourceId',
            'layoutFingerprint',
            'fileSize',
          ] as const
        ).some((key) => stored?.binding[key] !== owned[key]))
    ) {
      this.evidence.delete(owned.generationId);
      stored = undefined;
    }
    return stored;
  }

  private scheduleInspection(
    owned: RetrievedMovieBinding,
    layout: PreparationPieceLayout,
    complete: boolean,
  ): void {
    const now = this.now();
    // A settled failure is forgotten once its back-off has been idle for the longest step.
    for (const [id, retry] of this.retries) {
      if (retry.at + MAX_RETRY_MS <= now) this.retries.delete(id);
    }
    // Completion adds new evidence, so a failed prefix need not delay the first full scan.
    const retry = this.retries.get(owned.generationId);
    if (retry && retry.at > now && (retry.complete || !complete)) return;
    let failed = false;
    const work = this.prepare(owned, layout, complete)
      .catch(() => {
        failed = true;
        this.options.logger.warn(
          { event: 'playback.retrieved.inspection_unavailable' },
          'Completed movie inspection unavailable',
        );
      })
      .finally(() => {
        if (this.evidence.has(owned.generationId)) this.retries.delete(owned.generationId);
        else {
          // Repeated failures of the same evidence double the wait, 5 s up to 5 min; a prefix
          // that is merely still too short keeps the first step.
          const attempts = failed && retry?.complete === complete ? retry.attempts + 1 : 1;
          const delay = Math.min(FIRST_RETRY_MS * 2 ** (attempts - 1), MAX_RETRY_MS);
          this.retries.set(owned.generationId, { at: this.now() + delay, complete, attempts });
        }
        this.active = undefined;
      });
    this.active = work;
  }

  async inspect(
    binding: RetrievedMovieBinding,
    signal: AbortSignal,
  ): Promise<RetrievedMovieObservation | undefined> {
    signal.throwIfAborted();
    if (this.abort.signal.aborted) return undefined;
    const owned = Object.freeze({ ...binding });
    const stored = this.currentEvidence(owned);
    const snapshot = await this.options.control.observe(native(owned), signal);
    if (
      snapshot.state !== 'confirmed' ||
      !snapshot.observation.vpnReady ||
      !snapshot.observation.ratePolicyEnforced ||
      snapshot.observation.phase === 'failed'
    )
      return undefined;
    const layout = snapshot.observation.layout;
    if (fingerprintPreparationLayout(layout) !== owned.layoutFingerprint) return undefined;
    const pieces = snapshot.observation.completedPieces;
    const complete = pieces.length === layout.pieceHashes.length;
    let contiguous = 0;
    while (pieces[contiguous] === contiguous) contiguous++;
    const available = contiguous * layout.pieceSize;
    if (!stored) {
      if (!this.active && (complete || available >= 65536))
        this.scheduleInspection(owned, layout, complete);
      return undefined;
    }
    const buffer = startBufferTarget({
      fileSizeBytes: owned.fileSize,
      durationSec: stored.duration,
      startSec: 0,
      measuredBitsPerSec: null,
      verifiedContiguousBytes: 0,
    });
    const needed = Math.ceil(buffer.targetBytes);
    const evidence = stored;
    if (!Number.isSafeInteger(needed) || needed < 1 || needed > owned.fileSize) return undefined;
    if (available < needed) return undefined;
    const began = this.now();
    return this.pinned(owned, async () => {
      await this.options.files.read(owned.generationId, stored.identity, async (file) => {
        const reader = createVerifiedPreparationReader(stored.layout);
        for (let index = 0; index < Math.ceil(needed / reader.pieceSize); index++) {
          this.row(owned, evidence.identity);
          signal.throwIfAborted();
          const piece = await reader.read(file, index, signal); // NOSONAR — Recheck ownership and cancellation before each bounded read.
          if (!piece) throw new Error('Verified movie buffer unavailable');
        }
      });
      this.row(owned, stored.identity);
      const fresh = await this.options.control.observe(native(owned), signal);
      if (
        fresh.state !== 'confirmed' ||
        !fresh.observation.vpnReady ||
        !fresh.observation.ratePolicyEnforced
      )
        return undefined;
      return {
        ...owned,
        layout: stored.layout,
        durationSec: stored.duration,
        measuredBitsPerSec: null,
        observedAtMs: Math.min(began, fresh.observation.observedAtMs),
        vpnReady: true,
        container: 'mp4',
        frontIndexed: true,
        encrypted: false,
        frenchCaptions: { complete: true, text: stored.captions },
        media: { streams: stored.streams, originalLanguage: stored.originalLanguage },
        verifiedStartBytes: needed,
      };
    });
  }

  private async pinned<T>(binding: RetrievedMovieBinding, work: () => Promise<T>): Promise<T> {
    const pin = this.options.cache.pin(binding.generationId, 'operation');
    if (!pin) throw new Error('Movie inspection pin unavailable');
    let outcome: { readonly value: T } | { readonly error: unknown };
    try {
      outcome = { value: await work() };
    } catch (error) {
      // log: n/a — the error is kept in `outcome` and rethrown once the pin is released
      outcome = { error };
    }
    await this.options.control.waitForIdle();
    if (!this.options.cache.unpin(binding.generationId, pin))
      throw new Error('Movie inspection release unconfirmed');
    if ('error' in outcome) throw outcome.error;
    return outcome.value;
  }

  private async prepare(
    binding: RetrievedMovieBinding,
    layout: PreparationPieceLayout,
    complete: boolean,
  ): Promise<void> {
    const signal = AbortSignal.any([this.abort.signal, AbortSignal.timeout(600_000)]);
    const row = this.row(binding);
    if (!row.cacheObject) throw new Error('Movie file unavailable');
    const identity = Object.freeze({ ...row.cacheObject });
    const built = await this.pinned(binding, async (): Promise<Evidence | undefined> => {
      const checked: { prefix?: Buffer; profile: ClearMp4Profile | undefined } = {
        profile: undefined,
      };
      const prober = new VerifiedGenerationProber(this.options, async (prefix, caller) => {
        checked.profile = clearMp4Profile(prefix, complete ? undefined : binding.fileSize);
        if (!complete) {
          if (!checked.profile) return { durationSec: null, streams: [] };
          checked.prefix = Buffer.from(prefix);
        }
        if (!checked.profile) throw new Error('Unsupported or protected MP4 profile');
        return this.options.probe(prefix, caller);
      });
      const probed = await prober.inspect(binding, layout, signal);
      const profile = checked.profile;
      if (!complete && (!probed || !profile)) return undefined;
      if (!probed || !profile || !probed.durationSec || probed.durationSec <= 0)
        throw new Error('Movie metadata unavailable');
      const videos = probed.streams.filter((stream) => stream.type === 'video');
      const audios = probed.streams.filter((stream) => stream.type === 'audio');
      const subtitles = probed.streams.filter((stream) => stream.type === 'subtitle');
      const index = subtitles.findIndex(
        (stream) =>
          ['fr', 'fra', 'fre'].includes(stream.language?.toLowerCase() ?? '') &&
          stream.codec === 'mov_text',
      );
      if (
        videos.length !== profile.videoTracks ||
        videos[0]?.codec !== 'h264' ||
        audios.length !== profile.audioTracks ||
        audios.some((stream) => stream.codec !== 'aac') ||
        subtitles.length !== profile.subtitleTracks ||
        index < 0
      )
        throw new Error('Unsupported movie streams');
      await this.options.files.read(binding.generationId, identity, async (file) => {
        if (!(await wholeMp4(file, layout, signal))) throw new Error('Unsupported MP4 framing');
      });
      const verified = checked.prefix;
      const text = await this.options.captions(
        verified
          ? async (destination, stop) => {
              await pipeline([verified], destination, { signal: stop });
            }
          : createVerifiedGenerationInput(this.options, {
              generationId: binding.generationId,
              attemptId: binding.attemptId,
              layout,
              startBufferBytes: Math.min(layout.pieceSize, layout.fileSize),
              usage: 'operation',
            }),
        index,
        signal,
      );
      const captions = normalizeRetrievedCaptions(text, probed.durationSec, profile.prefixCueCount);
      if (!captions) throw new Error('Complete movie captions unavailable');
      const metadata = await this.options.metadata.details('movie', binding.tmdbId, signal);
      this.row(binding, identity);
      signal.throwIfAborted();
      return {
        binding,
        identity,
        epoch: row.reconciledEpoch,
        layout,
        duration: probed.durationSec,
        originalLanguage: metadata.originalLanguage ?? null,
        streams: probed.streams,
        captions,
      };
    });
    this.row(binding, identity);
    signal.throwIfAborted();
    if (!built) return;
    if (this.evidence.size === 4) this.evidence.delete(this.evidence.keys().next().value ?? '');
    this.evidence.set(binding.generationId, built);
  }

  async drain(): Promise<void> {
    await this.active;
  }
  async stop(): Promise<void> {
    this.abort.abort();
    await this.active;
    this.evidence.clear();
    this.retries.clear();
  }
}
