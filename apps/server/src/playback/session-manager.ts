import { randomUUID } from 'node:crypto';
import type { Dirent } from 'node:fs';
import { access, mkdir, mkdtemp, readdir, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import type { FastifyBaseLogger } from 'fastify';
import { effectiveAudioIndex } from '@popcorntv/shared';
import type { Role, StreamInfo } from '@popcorntv/shared';
import type { Caller } from '../http.js';
import {
  PLAYLIST_NAME,
  RETRIEVED_SUBTITLE_NAME,
  SEGMENT_PATTERN,
  copiesVideo,
  ffmpegArgs,
} from './ffmpeg-args.js';
import type { KeyframeProbe } from './keyframe-probe.js';
import type { TranscodeHandle, Transcoder, TranscodeInput } from './transcoder.js';

/** Tunables of the session lifecycle (state diagram 05); tests shorten them. */
export interface SessionManagerOptions {
  /** Response deadline only; overdue resource drain remains tracked and charged. */
  readonly drainTimeoutMs?: number;
  readonly transcoder: Transcoder;
  /**
   * Finds the keyframe a copied resume really starts at (ADR-0023); without it the
   * requested `startSec` is reported, one GOP late at most.
   */
  readonly keyframeProbe?: KeyframeProbe;
  /** Parent of every session directory (`TRANSCODE_DIR`). */
  readonly dir: string;
  /** `TRANSCODE_MAX_SESSIONS`: at it `open` frees a slot or answers `busy` (spec R5, R5b). */
  readonly maxSessions: number;
  readonly logger: FastifyBaseLogger;
  /** Without any request for this long the session is closed (spec R4). */
  readonly idleMs?: number;
  /** FFmpeg must write the playlist within this delay (spec 3d). */
  readonly readyTimeoutMs?: number;
  readonly pollMs?: number;
}

/** The user opening a session: the slot rule (spec R5b) depends on the role. */
export type Opener = Pick<Caller, 'userId' | 'role'>;

/**
 * Outcome of `open`: `busy` when `maxSessions` are running and none may be taken over,
 * `failed` when FFmpeg exits, writes no playlist within `readyTimeoutMs` or the session is
 * taken over meanwhile, `not_playable` without a video stream.
 */
export type OpenResult =
  | { readonly kind: 'ready'; readonly id: string; readonly offsetSec: number }
  | { readonly kind: 'not_playable' | 'busy' | 'failed' };

interface Session {
  readonly release?: () => void | Promise<void>;
  readonly withdraw?: () => Promise<void>;
  readonly authorized?: () => boolean;
  readonly hasCaptions: boolean;
  /**
   * The user who opened it: nobody else may read or close it through the routes (spec auth
   * R10); an owner's Play may still take its slot (spec hls-transcode R5b).
   */
  readonly owner: string;
  readonly role: Role;
  readonly dir: string;
  /** Media time at which FFmpeg really started; its playlist is served from there (ADR-0055). */
  readonly offsetSec: number;
  readonly handle: TranscodeHandle;
  readonly timer: NodeJS.Timeout;
}

/** Directory names `open` creates under `dir`; `clean` removes only these. */
const SESSION_PREFIX = 'session-';
/** `mkdtemp` appends six random characters to the prefix. */
const SESSION_DIR = /^session-[\w-]{6}$/;

const IDLE_MS = 60_000;
const READY_TIMEOUT_MS = 20_000;
const POLL_MS = 200;

/** Trusted admitted-media input; ownership transfers to open(), including failure cleanup. */
export interface VerifiedSessionSource {
  readonly feed: TranscodeInput;
  readonly release: () => void | Promise<void>;
  readonly withdraw?: () => Promise<void>;
  readonly authorized?: () => boolean;
  /** Complete normalized French WebVTT produced by trusted admission, never an HTTP body. */
  readonly captions?: string;
}

async function exists(path: string): Promise<boolean> {
  try {
    await access(path);
    return true;
  } catch {
    // log: n/a — existence probe
    return false;
  }
}

/** Why a session ended, in its `playback.session.closed` line (spec logging R5). */
export type CloseReason = 'stopped' | 'idle' | 'crash' | 'takeover' | 'not_ready' | 'shutdown';

/**
 * In-memory HLS sessions (ADR-0006 §3): one FFmpeg process and one private temp
 * directory each, closed on demand, after `idleMs` without `touch`, or by `closeAll`.
 */
export class SessionManager {
  private readonly sessions = new Map<string, Session>();
  /** Closing verified sources retain a capacity slot until descriptor/child drain. */
  private readonly closing = new Set<Promise<boolean>>();
  private shuttingDown = false;
  /** Opens past the limit check but not yet in `sessions` (between their awaits). */
  private starting = 0;
  private readonly idleMs: number;
  private readonly readyTimeoutMs: number;
  private readonly pollMs: number;

  constructor(private readonly options: SessionManagerOptions) {
    if (
      !Number.isSafeInteger(options.drainTimeoutMs ?? 2000) ||
      (options.drainTimeoutMs ?? 2000) < 1 ||
      (options.drainTimeoutMs ?? 2000) > 60_000
    )
      throw new RangeError('Invalid playback drain response timeout');
    this.idleMs = options.idleMs ?? IDLE_MS;
    this.readyTimeoutMs = options.readyTimeoutMs ?? READY_TIMEOUT_MS;
    this.pollMs = options.pollMs ?? POLL_MS;
  }

  /**
   * Starts FFmpeg on a confined real path and resolves once its playlist exists. Creates
   * one directory under `dir`, removed again on every failure path. `startSec` (media
   * seconds, 0 = from the start) is the resume offset (ADR-0007 §2); the routes never pass
   * one at or past the end of the file. At the limit, the slot of `opener`'s own oldest
   * session is taken over, else, for an owner, the oldest viewer session (spec R5b).
   */
  async open(
    opener: Opener,
    inputPath: string,
    streams: readonly StreamInfo[],
    startSec = 0,
    audioIndex = 0,
    source?: VerifiedSessionSource,
  ): Promise<OpenResult> {
    let transferred = false;
    const input = source?.feed;
    try {
      const refusal = this.refuseOpen(opener, inputPath, streams, startSec, audioIndex, input);
      if (refusal) return refusal;
      // Probed before the limit check: nothing may be awaited between it and the reservation.
      const offsetSec = await this.realStart(inputPath, streams, startSec, audioIndex);
      const preempted = this.preemptIfFull(opener);
      if (preempted === false) return { kind: 'busy' };
      // Reserved before the first await (nothing is awaited since the check), so concurrent
      // opens cannot both pass the limit.
      this.starting += 1;
      let dir: string;
      try {
        if (preempted && !(await preempted)) return { kind: 'busy' };
        await mkdir(this.options.dir, { recursive: true });
        dir = await mkdtemp(join(this.options.dir, SESSION_PREFIX));
        if (source?.captions !== undefined) {
          if (!(await this.writeCaptions(dir, source.captions))) return { kind: 'failed' };
        }
      } finally {
        this.starting -= 1;
      }
      const args = ffmpegArgs(
        inputPath,
        streams,
        dir,
        startSec,
        audioIndex,
        input ? 'verified' : 'file',
      );
      if (args === null) {
        await this.remove(dir);
        return { kind: 'not_playable' };
      }
      if (this.shuttingDown) {
        await this.remove(dir);
        return { kind: 'failed' };
      }
      const id = randomUUID();
      let exited = false;
      let handle: TranscodeHandle;
      try {
        const onExit = (code: number | null, stderrTail: string) => {
          exited = true;
          // `close` forgets the session before killing it: only a crash is still in the map.
          if (code === 0 || !this.sessions.has(id)) {
            this.options.logger.debug(
              { event: 'playback.ffmpeg.exit', session: id, code },
              'ffmpeg exited',
            );
            return;
          }
          this.options.logger.warn(
            { event: 'playback.ffmpeg.failed', session: id, code, stderrTail },
            'ffmpeg failed',
          );
          // A retrieved viewer may still be playing verified buffered segments. Keep its
          // lease/output until explicit close or idle; do not turn a decoder failure into EOF.
          if (input) return;
          // A crashed transcode must not hold the slot until the viewer gives up.
          void this.close(id, 'crash');
        };
        handle = input
          ? this.options.transcoder(args, onExit, input)
          : this.options.transcoder(args, onExit);
      } catch (error) {
        this.options.logger.error(
          { event: 'playback.ffmpeg.spawn_failed', err: error },
          'ffmpeg could not start',
        );
        await this.remove(dir);
        return { kind: 'failed' };
      }
      this.registerSession(id, opener, { dir, offsetSec, handle }, source);
      transferred = true;

      const deadline = Date.now() + this.readyTimeoutMs;
      const playlist = join(dir, PLAYLIST_NAME);
      const waitForPlaylist = async (): Promise<boolean> => {
        // A take-over may land while `exists` is in flight: only a live session is ready.
        if (await exists(playlist)) return this.sessions.has(id);
        if (exited || Date.now() >= deadline || !this.sessions.has(id)) return false;
        await delay(this.pollMs);
        return waitForPlaylist();
      };
      if (await waitForPlaylist()) {
        this.options.logger.info(
          {
            event: 'playback.session.opened',
            session: id,
            userId: opener.userId,
            startSec,
            offsetSec,
            audioIndex,
          },
          'transcode session opened',
        );
        return { kind: 'ready', id, offsetSec };
      }
      this.options.logger.warn(
        { event: 'playback.session.not_ready', session: id, exited },
        'transcode produced no playlist',
      );
      await this.close(id, 'not_ready');
      return { kind: 'failed' };
    } finally {
      if (!transferred) await source?.release();
    }
  }

  private refuseOpen(
    opener: Opener,
    inputPath: string,
    streams: readonly StreamInfo[],
    startSec: number,
    audioIndex: number,
    input: TranscodeInput | undefined,
  ): OpenResult | undefined {
    if (this.shuttingDown) return { kind: 'failed' };
    // Supplied only by admitted-media composition, never by browser request fields.
    if (
      input &&
      (inputPath !== 'pipe:0' ||
        startSec !== 0 ||
        ffmpegArgs(inputPath, streams, this.options.dir, startSec, audioIndex, 'verified') === null)
    )
      return { kind: 'not_playable' };
    // Known before any take-over: a title without video must not end someone's stream.
    if (!streams.some((stream) => stream.type === 'video')) return { kind: 'not_playable' };
    // A caller bound to be refused costs no probe.
    if (this.atLimit() && this.victimFor(opener) === undefined) return { kind: 'busy' };
    return undefined;
  }
  private registerSession(
    id: string,
    opener: Opener,
    run: Pick<Session, 'dir' | 'offsetSec' | 'handle'>,
    source?: VerifiedSessionSource,
  ): void {
    const timer = setTimeout(() => void this.close(id, 'idle'), this.idleMs);
    this.sessions.set(id, {
      owner: opener.userId,
      role: opener.role,
      ...run,
      timer,
      hasCaptions: source?.captions !== undefined,
      ...(source ? { release: source.release } : {}),
      ...(source?.withdraw ? { withdraw: source.withdraw } : {}),
      ...(source?.authorized ? { authorized: source.authorized } : {}),
    });
  }
  private preemptIfFull(opener: Opener): Promise<boolean> | false | undefined {
    if (this.atLimit()) {
      const victim = this.victimFor(opener);
      if (victim === undefined) return false;
      const { owner, role } = this.sessions.get(victim) ?? {};
      this.options.logger.info(
        {
          event: 'playback.session.takeover',
          session: victim,
          victimOwner: owner,
          victimRole: role,
          by: opener.userId,
        },
        'session taken over',
      );
      // `close` forgets the session synchronously: the slot is free before any await.
      return this.close(victim, 'takeover');
    }
    return undefined;
  }

  private async writeCaptions(dir: string, captions: string): Promise<boolean> {
    try {
      await writeFile(join(dir, RETRIEVED_SUBTITLE_NAME), captions, {
        flag: 'wx',
        mode: 0o600,
      });
    } catch {
      this.options.logger.warn(
        { event: 'playback.caption_unavailable' },
        'Playback captions could not be prepared',
      );
      await this.remove(dir);
      return false;
    }
    return true;
  }

  private atLimit(): boolean {
    return this.sessions.size + this.starting + this.closing.size >= this.options.maxSessions;
  }

  /**
   * Media time the converted part starts at (ADR-0023): FFmpeg's input `-ss` starts a copied
   * video on a keyframe before `startSec`, so the probe asks FFmpeg's own seek where; a
   * re-encoded video starts at `startSec`. A failed probe keeps `startSec`, as before #55.
   */
  private async realStart(
    inputPath: string,
    streams: readonly StreamInfo[],
    startSec: number,
    audioIndex: number,
  ): Promise<number> {
    const probe = this.options.keyframeProbe;
    if (startSec <= 0 || probe === undefined || !copiesVideo(streams)) return startSec;
    try {
      // The same audio map as `ffmpegArgs`: the timeline starts at its earliest packet.
      const audioTrack = streams.some((stream) => stream.type === 'audio')
        ? effectiveAudioIndex(streams, audioIndex)
        : null;
      return await probe(inputPath, startSec, audioTrack);
    } catch (error) {
      this.options.logger.warn(
        { event: 'playback.keyframe.failed', err: error, startSec },
        'keyframe probe failed, reporting the requested start',
      );
      return startSec;
    }
  }

  /**
   * The session whose slot `opener` may take at the limit (spec R5b): their own oldest, else
   * for an owner the oldest viewer one; `sessions` iterates in insertion order.
   */
  private victimFor(opener: Opener): string | undefined {
    const entries = [...this.sessions];
    const own = entries.find(([, session]) => session.owner === opener.userId);
    if (own !== undefined) return own[0];
    if (opener.role !== 'owner') return undefined;
    return entries.find(([, session]) => session.role === 'viewer')?.[0];
  }

  /** True when the session is live and was opened by `userId`; another user's reads as unknown. */
  ownedBy(id: string, userId: string): boolean {
    const session = this.sessions.get(id);
    if (session?.owner !== userId) return false;
    try {
      if (session.authorized?.() === false) {
        void this.close(id, 'stopped');
        return false;
      }
      return true;
    } catch {
      this.options.logger.warn(
        { event: 'playback.policy_unavailable' },
        'Playback policy unavailable',
      );
      void this.close(id, 'stopped');
      return false;
    }
  }

  /** Resets the idle timer; false for an unknown or closed session. */
  touch(id: string): boolean {
    const session = this.sessions.get(id);
    session?.timer.refresh();
    return session !== undefined;
  }

  /**
   * Absolute path of a playlist or segment of the session, or null when the name is not
   * one FFmpeg writes: no path is ever built from an unchecked URL segment.
   */
  filePath(id: string, name: string): string | null {
    const session = this.sessions.get(id);
    if (session === undefined) return null;
    if (
      name !== PLAYLIST_NAME &&
      !SEGMENT_PATTERN.test(name) &&
      !(session.hasCaptions && name === RETRIEVED_SUBTITLE_NAME)
    )
      return null;
    return join(session.dir, name);
  }

  /** Media time at which the session's converted part starts; 0 for an unknown session. */
  offsetSec(id: string): number {
    return this.sessions.get(id)?.offsetSec ?? 0;
  }

  /** Withdraws the session; false means unknown or drain unconfirmed, with capacity retained. */
  async close(id: string, reason: CloseReason = 'stopped'): Promise<boolean> {
    const session = this.sessions.get(id);
    if (session === undefined) return false;
    this.sessions.delete(id);
    this.options.logger.info(
      { event: 'playback.session.closed', session: id, reason },
      'transcode session closed',
    );
    clearTimeout(session.timer);
    const draining = (async () => {
      try {
        session.handle.kill();
        await Promise.all([session.handle.settled, session.withdraw?.()]);
        await this.remove(session.dir);
        await session.release?.();
        return true;
      } catch {
        this.options.logger.warn(
          { event: 'playback.session.drain_unconfirmed' },
          'Playback resources remain unconfirmed',
        );
        return false;
      }
    })();
    this.closing.add(draining);
    void draining.then((confirmed) => {
      if (confirmed) this.closing.delete(draining);
    });
    return this.waitForDrain(draining);
  }

  private async waitForDrain(drain: Promise<boolean>): Promise<boolean> {
    let timer: NodeJS.Timeout | undefined;
    try {
      return await Promise.race([
        drain,
        new Promise<boolean>((resolve) => {
          timer = setTimeout(() => resolve(false), this.options.drainTimeoutMs ?? 2000);
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * Removes leftovers of a previous run: only directories named like `mkdtemp` made them
   * and holding nothing but FFmpeg output, so a misconfigured `TRANSCODE_DIR` never
   * wipes anything else.
   */
  async clean(): Promise<void> {
    let entries: Dirent[];
    try {
      entries = await readdir(this.options.dir, { withFileTypes: true });
    } catch {
      // log: n/a — no TRANSCODE_DIR yet means nothing to clean
      return;
    }
    const candidates = entries.filter(
      (entry) => entry.isDirectory() && SESSION_DIR.test(entry.name),
    );
    const owned = await Promise.all(
      candidates.map(async (entry) => {
        const dir = join(this.options.dir, entry.name);
        return (await holdsOnlyFfmpegOutput(dir)) ? dir : null;
      }),
    );
    await Promise.all(owned.flatMap((dir) => (dir ? [this.remove(dir)] : [])));
  }

  /**
   * Never rejects: the idle timer calls `close` without awaiting it, and a SIGKILLed FFmpeg
   * may still be writing while the tree is removed (ENOTEMPTY), so it is retried and logged.
   */
  private async remove(dir: string): Promise<void> {
    try {
      await rm(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
    } catch (error) {
      this.options.logger.error(
        { event: 'playback.session.cleanup_failed', err: error, dir },
        'session directory not removed',
      );
    }
  }

  /** Withdraw all sessions; bounded waiting reports any resource drain still unconfirmed. */
  async closeAll(): Promise<void> {
    this.shuttingDown = true;
    await Promise.all([...this.sessions.keys()].map((id) => this.close(id, 'shutdown')));
    if (
      !(await this.waitForDrain(
        Promise.all(this.closing).then((results) => results.every(Boolean)),
      ))
    )
      this.options.logger.warn(
        { event: 'playback.shutdown_unconfirmed' },
        'Playback shutdown remains unconfirmed',
      );
  }
}

/** True when every entry is a playlist or segment FFmpeg writes (`.tmp` while in flight). */
async function holdsOnlyFfmpegOutput(dir: string): Promise<boolean> {
  try {
    const names = await readdir(dir);
    return names.every((name) => {
      const final = name.endsWith('.tmp') ? name.slice(0, -'.tmp'.length) : name;
      return (
        final === PLAYLIST_NAME || final === RETRIEVED_SUBTITLE_NAME || SEGMENT_PATTERN.test(final)
      );
    });
  } catch {
    // log: n/a — an unreadable directory is not ours to remove
    return false;
  }
}
