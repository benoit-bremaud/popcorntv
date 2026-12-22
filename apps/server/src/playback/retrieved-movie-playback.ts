import { randomUUID } from 'node:crypto';
import { startBufferTarget, versionVerdict } from '@popcorntv/shared';
import type {
  RetrievedMovieStart,
  RetrievedMovieReadiness,
  VersionEvidence,
  StreamInfo,
  StartBufferTarget,
} from '@popcorntv/shared';
import type { FastifyBaseLogger } from 'fastify';
import type { RetrievalCache } from '../retrieval/cache.js';
import type { CacheFiles } from '../retrieval/cache-files.js';
import type { CacheRepository } from '../retrieval/cache-repository.js';
import type {
  RetrievalAccountPolicy,
  RetrievalScheduler,
  SchedulerPrincipal,
} from '../retrieval/scheduler.js';
import {
  fingerprintPreparationLayout,
  MAX_PREPARATION_PIECES,
} from '../retrieval/verified-ranges.js';
import type { PreparationPieceLayout } from '../retrieval/verified-ranges.js';
import type { Opener, SessionManager, VerifiedSessionSource } from './session-manager.js';
import type {
  RetrievedMovieBinding,
  RetrievedMovieRepository,
} from './retrieved-movie-repository.js';
import { createVerifiedGenerationSource } from './verified-generation-input.js';
import { normalizeRetrievedCaptions } from './retrieved-captions.js';
import { PLAYLIST_NAME, RETRIEVED_SUBTITLE_NAME } from './ffmpeg-args.js';

/** Fresh trusted media-probe evidence for one exact accepted generation, not client telemetry. */
export interface RetrievedMovieObservation extends RetrievedMovieBinding {
  readonly observedAtMs: number;
  readonly layout: PreparationPieceLayout;
  readonly durationSec: number;
  readonly measuredBitsPerSec: number | null;
  readonly vpnReady: boolean;
  readonly media: VersionEvidence;
  readonly container: 'mp4' | 'other';
  readonly frontIndexed: boolean;
  readonly encrypted: boolean;
  /** Freshly hash-checked startup window from the concrete inspector; not browser input. */
  readonly verifiedStartBytes?: number;
  /** Adapter attests the entire cue set was obtained and associated with this generation. */
  readonly frenchCaptions: { readonly complete: boolean; readonly text: string } | null;
}

/** Actual media/cache boundaries; a configured discovery indexer alone cannot provide these. */
export interface RetrievedMoviePlaybackOptions {
  readonly cache: Pick<RetrievalCache, 'refresh' | 'isCurrent' | 'pin' | 'unpin'>;
  readonly repository: Pick<CacheRepository, 'list'>;
  readonly files: Pick<CacheFiles, 'read'>;
  readonly inspect: (
    binding: RetrievedMovieBinding,
    signal: AbortSignal,
  ) => Promise<RetrievedMovieObservation | undefined>;
}

type PendingState = Exclude<RetrievedMovieStart['state'], 'ready'>;
function validStartBytes(bytes: number, fileSize: number): boolean {
  return Number.isSafeInteger(bytes) && bytes >= 0 && bytes <= fileSize;
}

function pending(
  state: PendingState,
  fillRatio = 0,
  retryAtMs: number | null = null,
): Exclude<RetrievedMovieStart, { readonly state: 'ready' }> {
  return { state, fillRatio, retryAtMs };
}

type Admission =
  | Exclude<RetrievedMovieStart, { readonly state: 'ready' }>
  | {
      readonly state: 'admitted';
      readonly binding: RetrievedMovieBinding;
      readonly layout: PreparationPieceLayout;
      readonly streams: readonly StreamInfo[];
      readonly durationSec: number;
      readonly buffer: StartBufferTarget;
      readonly captions: string;
    };

function admittedMedia(
  binding: RetrievedMovieBinding,
  observed: RetrievedMovieObservation,
  audioIndex: number,
) {
  if (
    !Array.isArray(observed.layout.pieceHashes) ||
    observed.layout.pieceHashes.length > MAX_PREPARATION_PIECES ||
    !Array.isArray(observed.media.streams) ||
    observed.media.streams.length > 128
  )
    return pending('unsupported');
  const layout = Object.freeze({
    ...observed.layout,
    pieceHashes: Object.freeze([...observed.layout.pieceHashes]),
  });
  if (
    fingerprintPreparationLayout(layout) !== binding.layoutFingerprint ||
    layout.fileSize !== binding.fileSize
  )
    return pending('unavailable');
  const captions =
    observed.frenchCaptions?.complete === true
      ? normalizeRetrievedCaptions(observed.frenchCaptions.text, observed.durationSec)
      : undefined;
  if (
    observed.container !== 'mp4' ||
    observed.frontIndexed !== true ||
    observed.encrypted !== false ||
    !captions
  )
    return pending('unsupported');
  const streams = observed.media.streams.map((stream) => Object.freeze({ ...stream }));
  const audios = streams.filter((stream) => stream.type === 'audio');
  if (
    !Number.isInteger(audioIndex) ||
    audioIndex < 0 ||
    !audios[audioIndex] ||
    audios[audioIndex]?.codec.toLowerCase() !== 'aac' ||
    streams.find((stream) => stream.type === 'video')?.codec.toLowerCase() !== 'h264'
  )
    return pending('unsupported');
  if (
    versionVerdict({ ...observed.media, streams, externalSubtitleLanguages: ['fr'] }).state !==
    'conforming'
  )
    return pending('unsupported');
  if (
    observed.verifiedStartBytes !== undefined &&
    !validStartBytes(observed.verifiedStartBytes, binding.fileSize)
  )
    return pending('unavailable');
  return { state: 'supported' as const, layout, captions, streams };
}

function demandFailure(state: string): PendingState {
  if (state === 'not_allowed' || state === 'vpn_unavailable' || state === 'source_unavailable')
    return state;
  return 'busy';
}

function sessionFailure(kind: 'busy' | 'not_playable' | 'failed'): PendingState {
  if (kind === 'busy') return 'busy';
  return kind === 'not_playable' ? 'unsupported' : 'unavailable';
}

/** One bounded admission at a time; a timed-out underlying operation retains its occupied slot. */
export class RetrievedMoviePlayback {
  private readonly abort = new AbortController();
  private active: Promise<unknown> | undefined;

  constructor(
    private readonly options: RetrievedMoviePlaybackOptions,
    private readonly movies: Pick<RetrievedMovieRepository, 'find'>,
    private readonly sessions: Pick<SessionManager, 'open' | 'close'>,
    private readonly scheduler: Pick<RetrievalScheduler, 'canRequest' | 'request' | 'close'>,
    private readonly authorize: (
      principal: SchedulerPrincipal,
    ) => RetrievalAccountPolicy | undefined,
    private readonly logger: Pick<FastifyBaseLogger, 'warn'>,
    private readonly now: () => number = Date.now,
  ) {}

  allowed(principal: SchedulerPrincipal): boolean {
    try {
      return this.authorize(principal)?.adult === true && this.scheduler.canRequest(principal);
    } catch {
      this.logger.warn(
        { event: 'playback.retrieved.policy_unavailable' },
        'Retrieved playback policy unavailable',
      );
      return false;
    }
  }

  async open(
    opener: Opener,
    profileId: string,
    tmdbId: number,
    audioIndex: number,
    caller?: AbortSignal,
  ): Promise<RetrievedMovieStart> {
    const principal = Object.freeze({ accountId: opener.userId, profileId });
    if (!this.allowed(principal)) return pending('not_allowed');
    if (this.abort.signal.aborted) return pending('unavailable');
    if (this.active) return pending('busy', 0, this.now() + 1000);
    const signal = AbortSignal.any([
      this.abort.signal,
      AbortSignal.timeout(35_000),
      ...(caller ? [caller] : []),
    ]);
    const operation = this.start(opener, principal, tmdbId, audioIndex, signal).finally(() => {
      this.active = undefined;
    });
    this.active = operation;
    try {
      return await this.wait(operation, signal);
    } catch {
      this.logger.warn(
        { event: 'playback.retrieved.open_unavailable' },
        'Retrieved playback admission unavailable',
      );
      return pending('unavailable', 0, this.now() + 1000);
    }
  }

  async stop(): Promise<boolean> {
    this.abort.abort();
    if (!this.active) return true;
    try {
      await this.wait(
        // log: n/a — settlement only; the drained operation reports its own failure
        this.active.catch(() => undefined),
        AbortSignal.timeout(2000),
      );
      return true;
    } catch {
      this.logger.warn(
        { event: 'playback.retrieved.shutdown_unconfirmed' },
        'Retrieved admission shutdown remains unconfirmed',
      );
      return false;
    }
  }

  /** Reuses admission checks without opening a session or adding playback-priority demand. */
  async readiness(
    principal: SchedulerPrincipal,
    tmdbId: number,
    caller?: AbortSignal,
  ): Promise<RetrievedMovieReadiness> {
    if (!this.allowed(principal)) return pending('not_allowed');
    if (this.abort.signal.aborted) return pending('unavailable');
    if (this.active) return pending('busy', 0, this.now() + 1000);
    const signal = AbortSignal.any([
      this.abort.signal,
      AbortSignal.timeout(15_000),
      ...(caller ? [caller] : []),
    ]);
    const operation = (async (): Promise<RetrievedMovieReadiness> => {
      const admission = await this.admit(principal, tmdbId, 0, signal);
      signal.throwIfAborted();
      return admission.state === 'admitted'
        ? {
            state: 'buffered',
            fillRatio: 1,
            retryAtMs: null,
            playbackMayPause: admission.buffer.playbackMayPause,
          }
        : admission;
    })().finally(() => {
      this.active = undefined;
    });
    this.active = operation;
    try {
      return await this.wait(operation, signal);
    } catch {
      this.logger.warn(
        { event: 'playback.retrieved.readiness_unavailable' },
        'Retrieved readiness unavailable',
      );
      return pending('unavailable', 0, this.now() + 1000);
    }
  }

  private observationFailure(observed: RetrievedMovieObservation) {
    const at = this.now();
    if (
      !Number.isSafeInteger(at) ||
      at < 0 ||
      !Number.isSafeInteger(observed.observedAtMs) ||
      observed.observedAtMs < 0 ||
      observed.observedAtMs > at ||
      at - observed.observedAtMs > 5000
    )
      return pending('unavailable');
    if (observed.vpnReady !== true) return pending('vpn_unavailable', 0, this.now() + 1000);
    return undefined;
  }

  private async admit(
    principal: SchedulerPrincipal,
    tmdbId: number,
    audioIndex: number,
    signal: AbortSignal,
  ): Promise<Admission> {
    signal.throwIfAborted();
    const binding = this.movies.find(tmdbId);
    if (!binding) return pending('waiting', 0, this.now() + 1000);
    const observed = await this.options.inspect(Object.freeze({ ...binding }), signal);
    signal.throwIfAborted();
    if (!this.allowed(principal)) return pending('not_allowed');
    if (!observed || !this.matches(binding, observed)) return pending('unavailable');
    const failure = this.observationFailure(observed);
    if (failure) return failure;
    const { durationSec, measuredBitsPerSec } = observed;
    const media = admittedMedia(binding, observed, audioIndex);
    if (media.state !== 'supported') return media;
    const { layout, captions, streams } = media;
    let contiguous: number;
    if (observed.verifiedStartBytes !== undefined) {
      contiguous = observed.verifiedStartBytes;
    } else {
      const refreshed = await this.options.cache.refresh(binding.generationId, signal);
      signal.throwIfAborted();
      if (refreshed.state !== 'reconciled')
        return pending(refreshed.state === 'busy' ? 'busy' : 'unavailable');
      contiguous = refreshed.ranges.find((range) => range.start === 0)?.end ?? 0;
    }
    const buffer = startBufferTarget({
      fileSizeBytes: binding.fileSize,
      durationSec,
      startSec: 0,
      measuredBitsPerSec,
      verifiedContiguousBytes: contiguous,
    });
    if (!buffer.full) return pending('waiting', buffer.fillRatio, this.now() + 1000);
    // Re-read durable acceptance after asynchronous probes/reconciliation; imports/retirement
    // cannot redirect this start to a newly selected source or generation.
    const current = this.movies.find(tmdbId);
    if (!current || !this.matches(binding, current) || !this.allowed(principal))
      return pending('unavailable');
    return { state: 'admitted', binding, layout, streams, durationSec, buffer, captions };
  }

  private async start(
    opener: Opener,
    principal: SchedulerPrincipal,
    tmdbId: number,
    audioIndex: number,
    signal: AbortSignal,
  ): Promise<RetrievedMovieStart> {
    const admission = await this.admit(principal, tmdbId, audioIndex, signal);
    if (admission.state !== 'admitted') return admission;
    const { binding, layout, streams, durationSec, buffer, captions } = admission;
    const consumerId = `playback_${randomUUID()}`;
    let withdrawn: Promise<void> | undefined;
    const withdraw = (): Promise<void> => {
      withdrawn ??= (async () => {
        await this.scheduler.close(principal, consumerId);
      })();
      return withdrawn;
    };
    let source: VerifiedSessionSource | undefined;
    let handedOff = false;
    try {
      const demand = await this.scheduler.request(
        principal,
        consumerId,
        binding.targetId,
        'playback',
      );
      signal.throwIfAborted();
      const selected = this.movies.find(tmdbId);
      if (!selected || !this.matches(binding, selected) || !this.allowed(principal))
        return pending('unavailable');
      if (!['retrieving', 'buffered'].includes(demand.state))
        return pending(demandFailure(demand.state), buffer.fillRatio, demand.retryAtMs);
      source = createVerifiedGenerationSource(this.options, {
        generationId: binding.generationId,
        attemptId: binding.attemptId,
        layout,
        startBufferBytes: Math.ceil(buffer.targetBytes),
      });
      const held = source;
      const owned: VerifiedSessionSource = {
        feed: held.feed,
        captions,
        withdraw,
        authorized: () => this.allowed(principal),
        release: async () => {
          await withdraw();
          await held.release();
        },
      };
      handedOff = true;
      const result = await this.sessions.open(opener, 'pipe:0', streams, 0, audioIndex, owned);
      if (result.kind !== 'ready') return pending(sessionFailure(result.kind));
      if (signal.aborted || !this.allowed(principal)) {
        await this.sessions.close(result.id);
        return pending('unavailable');
      }
      const base = `/playback/sessions/${result.id}`;
      return {
        state: 'ready',
        playback: {
          mode: 'hls',
          sessionId: result.id,
          url: `${base}/${PLAYLIST_NAME}`,
          startSec: 0,
          offsetSec: 0,
        },
        durationSec,
        playbackMayPause: buffer.playbackMayPause,
        subtitle: { language: 'fr', url: `${base}/${RETRIEVED_SUBTITLE_NAME}` },
      };
    } finally {
      if (!handedOff) {
        await withdraw();
        await source?.release();
      }
    }
  }

  private matches(expected: RetrievedMovieBinding, actual: RetrievedMovieBinding): boolean {
    return (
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
    ).every((field) => expected[field] === actual[field]);
  }

  private async wait<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
    let cancel: () => void = () => undefined;
    const cancelled = new Promise<never>((_resolve, reject) => {
      cancel = () => reject(new Error('Retrieved playback cancelled'));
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
