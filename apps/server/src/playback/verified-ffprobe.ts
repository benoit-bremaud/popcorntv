import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { localInputArgs } from '../ffmpeg-input.js';
import { parseFfprobeOutput } from '../library/ffprobe.js';
import type { ProbeResult } from '../library/ffprobe.js';
import { hasControlChar } from '../library/path-guard.js';

const execFileAsync = promisify(execFile);
export const MAX_PROBE_PREFIX_BYTES = 8 * 1024 * 1024;
export type VerifiedPrefixProbe = (prefix: Uint8Array, signal: AbortSignal) => Promise<ProbeResult>;

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value))
    throw new Error('Invalid probe output');
  return value as Record<string, unknown>;
}
function text(value: unknown): string | undefined {
  if (value === undefined) return undefined;
  if (typeof value !== 'string' || value.length > 128 || hasControlChar(value))
    throw new Error('Invalid probe text');
  return value;
}
function dimension(value: unknown): number | undefined {
  if (value === undefined) return undefined;
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0 || value > 65_536)
    throw new Error('Invalid probe dimension');
  return value;
}

/** Probe metadata only; this does not prove encryption absence, captions or playback readiness. */
function decode(raw: string): ProbeResult {
  if (Buffer.byteLength(raw) > 4 * 1024 * 1024) throw new Error('Probe output budget exceeded');
  const parsed: unknown = JSON.parse(raw);
  const value = record(parsed);
  const format = value['format'] === undefined ? {} : record(value['format']);
  const entries = value['streams'];
  if (!Array.isArray(entries) || entries.length > 128) throw new Error('Invalid probe streams');
  const streams = entries.map((entry: unknown) => {
    const stream = record(entry);
    const tags = stream['tags'] === undefined ? {} : record(stream['tags']);
    const disposition = stream['disposition'] === undefined ? {} : record(stream['disposition']);
    const attached = disposition['attached_pic'];
    if (attached !== undefined && attached !== 0 && attached !== 1)
      throw new Error('Invalid probe disposition');
    return {
      codec_type: text(stream['codec_type']),
      codec_name: text(stream['codec_name']),
      width: dimension(stream['width']),
      height: dimension(stream['height']),
      tags: { language: text(tags['language']) },
      disposition: { attached_pic: attached },
    };
  });
  return parseFfprobeOutput({ format: { duration: text(format['duration']) }, streams });
}

/** Fixed pipe-only process boundary; awaits actual child close even when abort rejects early. */
export function createVerifiedFfprobe(
  ffprobePath: string,
  execute: typeof execFileAsync = execFileAsync,
): VerifiedPrefixProbe {
  return async (prefix, signal) => {
    if (signal.aborted) throw new Error('Verified media probe unavailable');
    if (prefix.byteLength < 1 || prefix.byteLength > MAX_PROBE_PREFIX_BYTES)
      throw new RangeError('Invalid verified probe input budget');
    const input = Buffer.from(prefix);
    const execution = execute(
      ffprobePath,
      [
        '-v',
        'error',
        '-print_format',
        'json',
        '-show_format',
        '-show_streams',
        ...localInputArgs('verified'),
        '-i',
        'pipe:0',
      ],
      {
        encoding: 'utf8',
        timeout: 30_000,
        killSignal: 'SIGKILL',
        maxBuffer: 4 * 1024 * 1024,
        signal,
      },
    );
    const child = execution.child;
    const closed = new Promise<void>((resolve) => {
      child.once('close', () => resolve());
    });
    const pipe = child.stdin;
    let inputFailed = !pipe;
    const pipeError = (error: NodeJS.ErrnoException) => {
      // log: n/a — early metadata-only exit can leave a valid verified prefix unconsumed.
      if (error.code !== 'EPIPE') {
        inputFailed = true;
        child.kill('SIGKILL');
      }
    };
    pipe?.on('error', pipeError);
    let metadata: ProbeResult | undefined;
    let failed = false;
    try {
      if (!pipe) child.kill('SIGKILL');
      else {
        try {
          pipe.end(input);
        } catch {
          // log: n/a — the failure flag makes the probe result report the failure
          inputFailed = true;
          child.kill('SIGKILL');
        }
      }
      const { stdout } = await execution;
      if (inputFailed) throw new Error('Missing probe input pipe');
      metadata = decode(stdout);
    } catch {
      // log: n/a — the failure flag makes the probe result report the failure
      child.kill('SIGKILL');
      failed = true;
    } finally {
      await closed;
      pipe?.off('error', pipeError);
    }
    if (failed || inputFailed || signal.aborted || !metadata)
      throw new Error('Verified media probe unavailable');
    return metadata;
  };
}
