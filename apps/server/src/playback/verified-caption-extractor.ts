import { spawn as nodeSpawn } from 'node:child_process';
import { localInputArgs } from '../ffmpeg-input.js';
import type { TranscodeInput } from './transcoder.js';

export type VerifiedCaptionExtractor = (
  input: TranscodeInput,
  subtitleIndex: number,
  signal: AbortSignal,
) => Promise<string>;

/** Complete pipe-only extraction; success requires verified source EOF and actual child close. */
export function createVerifiedCaptionExtractor(
  ffmpegPath: string,
  spawn: typeof nodeSpawn = nodeSpawn,
): VerifiedCaptionExtractor {
  return async (input, subtitleIndex, caller) => {
    if (!Number.isSafeInteger(subtitleIndex) || subtitleIndex < 0 || subtitleIndex > 127)
      throw new RangeError('Invalid subtitle stream');
    const stop = new AbortController();
    const signal = AbortSignal.any([caller, stop.signal, AbortSignal.timeout(120_000)]);
    signal.throwIfAborted();
    const child = spawn(
      ffmpegPath,
      [
        '-v',
        'error',
        '-nostdin',
        ...localInputArgs('verified'),
        '-i',
        'pipe:0',
        '-map',
        `0:s:${subtitleIndex}`,
        '-vn',
        '-an',
        '-c:s',
        'webvtt',
        '-f',
        'webvtt',
        'pipe:1',
      ],
      { shell: false, stdio: ['pipe', 'pipe', 'pipe'] },
    );
    let failed = false;
    let bytes = 0;
    const chunks: Buffer[] = [];
    const kill = () => {
      if (failed) return;
      failed = true;
      stop.abort();
      child.kill('SIGKILL');
    };
    const closed = new Promise<number | null>((resolve) => child.once('close', resolve));
    child.on('error', kill);
    child.stdin.on('error', kill);
    child.stdout.on('data', (part: Buffer) => {
      bytes += part.length;
      if (bytes > 1024 * 1024) kill();
      else chunks.push(Buffer.from(part));
    });
    child.stderr.resume();
    signal.addEventListener('abort', kill, { once: true });
    if (signal.aborted) kill();
    let fed = false;
    const feeding = (async () => {
      try {
        await input(child.stdin, signal);
        fed = child.stdin.writableFinished;
      } catch {
        // log: n/a — the killed child exits non-zero and the extraction reports it
        kill();
      }
    })();
    const code = await closed;
    if (code !== 0 || !child.stdin.writableFinished) kill();
    await feeding;
    signal.removeEventListener('abort', kill);
    if (failed || signal.aborted || code !== 0 || !fed)
      throw new Error('Verified caption extraction unavailable');
    const raw = Buffer.concat(chunks);
    const text = raw.toString('utf8');
    if (!raw.equals(Buffer.from(text, 'utf8'))) throw new Error('Invalid caption encoding');
    return text;
  };
}
