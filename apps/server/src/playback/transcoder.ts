import { spawn as nodeSpawn } from 'node:child_process';
import type { Writable } from 'node:stream';

/** A running FFmpeg process, as the session manager sees it. */
export interface TranscodeHandle {
  /** Present for verified input: resolves only after child stdio and source ownership drain. */
  readonly settled?: Promise<void>;
  /** SIGKILL; safe to call after exit. */
  kill(): void;
}

/** Called once when the process ends: exit code (null when killed) and the stderr tail. */
export type ExitListener = (code: number | null, stderrTail: string) => void;

/** Trusted feeder owns its generation pin/descriptor until this operation settles. */
export type TranscodeInput = (destination: Writable, signal: AbortSignal) => Promise<void>;

/**
 * Single playback process boundary. Adapters accepting verified input must acknowledge
 * actual child/source drain in handle.settled. onExit is called exactly once, including
 * missing binaries; verified success waits for source cleanup after stdin EOF.
 */
export type Transcoder = (
  args: readonly string[],
  onExit: ExitListener,
  input?: TranscodeInput,
) => TranscodeHandle;

/** `child_process.spawn`, injected by the transcoder's tests. */
export type Spawn = typeof nodeSpawn;

/** FFmpeg errors are short; keep only the end so a chatty failure cannot grow memory. */
const STDERR_TAIL_BYTES = 2048;

/** Builds a transcoder running `ffmpegPath` without a shell, stdout ignored, stderr tailed. */
export function createTranscoder(ffmpegPath: string, spawn: Spawn = nodeSpawn): Transcoder {
  return (args, onExit, input) => {
    const child = spawn(ffmpegPath, [...args], {
      stdio: [input ? 'pipe' : 'ignore', 'ignore', 'pipe'],
    });
    const abort = new AbortController();
    let childClosed: () => void = () => undefined;
    const closed = new Promise<void>((resolve) => {
      childClosed = resolve;
    });
    child.once('close', childClosed);
    let tail = '';
    let done = false;
    let sourceFailed = false;
    let feeding: Promise<void> = Promise.resolve();
    const finish = (code: number | null): void => {
      if (done) return;
      done = true;
      const premature = input !== undefined && code === 0 && child.stdin?.writableFinished !== true;
      // Valid media EOF precedes asynchronous descriptor cleanup. Do not cancel that cleanup
      // or classify its still-pending ownership acknowledgement as a decoding failure.
      if (code !== 0 || premature) abort.abort();
      const report = () => {
        const failed = sourceFailed || premature;
        onExit(failed ? null : code, failed ? 'Verified input unavailable' : tail);
      };
      if (input && code === 0)
        queueMicrotask(() => {
          void feeding.then(report);
        });
      else report();
    };
    child.stderr?.on('data', (chunk: Buffer) => {
      tail = (tail + chunk.toString('utf8')).slice(-STDERR_TAIL_BYTES);
    });
    // `error` covers a missing binary (ENOENT): no `exit` follows it.
    child.on('error', (error) => {
      tail = error.message;
      finish(null);
    });
    child.on('exit', (code) => finish(code));
    if (input)
      child.stdin?.on('error', () => {
        sourceFailed = true;
        abort.abort();
        if (!done) child.kill('SIGKILL');
      });
    const feed = async (): Promise<void> => {
      if (!input) return;
      try {
        if (!child.stdin) throw new Error('Missing input pipe');
        await input(child.stdin, abort.signal);
      } catch {
        // log: n/a — a failed feed becomes `sourceFailed`, reported by the session result
        // A missing/corrupt piece is a failed source, never a successful EOF. Retain ownership
        // until the actual child close event and the feeder have both settled.
        sourceFailed = true;
        if (!done) child.kill('SIGKILL');
      }
    };
    feeding = feed();
    return {
      ...(input ? { settled: Promise.all([closed, feeding]).then(() => undefined) } : {}),
      kill: () => {
        abort.abort();
        if (!done) child.kill('SIGKILL');
      },
    };
  };
}
