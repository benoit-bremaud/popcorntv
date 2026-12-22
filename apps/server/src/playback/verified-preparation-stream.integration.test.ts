import { execFileSync, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { mkdtemp, open, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { setTimeout as delay } from 'node:timers/promises';
import { describe, expect, it } from 'vitest';
import { verifiedPreparationStream } from './verified-preparation-stream.js';

describe.runIf(process.env['FFMPEG_IT'] === '1')('verified progressive input with FFmpeg', () => {
  it('decodes video before the controlled writer completes the same cache file', async () => {
    const directory = await mkdtemp(join(tmpdir(), 'popcorntv-progressive-input-'));
    try {
      const source = join(directory, 'reference.mp4');
      execFileSync(
        'ffmpeg',
        [
          '-v',
          'error',
          '-filter_threads',
          '1',
          '-f',
          'lavfi',
          '-i',
          'testsrc=size=320x180:rate=24:duration=10',
          '-f',
          'lavfi',
          '-i',
          'sine=duration=10',
          '-c:v',
          'libx264',
          '-threads:v',
          '1',
          '-pix_fmt',
          'yuv420p',
          '-g',
          '24',
          '-c:a',
          'aac',
          '-movflags',
          '+faststart',
          source,
        ],
        { timeout: 20_000, maxBuffer: 1024 * 1024 },
      );
      const bytes = await readFile(source);
      const pieceSize = 4096;
      const hashes: string[] = [];
      for (let start = 0; start < bytes.length; start += pieceSize) {
        hashes.push(
          createHash('sha1')
            .update(bytes.subarray(start, start + pieceSize))
            .digest('hex'),
        );
      }
      const initialBytes = Math.floor(hashes.length / 2) * pieceSize;
      expect(initialBytes).toBeGreaterThan(pieceSize);
      expect(initialBytes).toBeLessThan(bytes.length);
      const file = await open(join(directory, 'payload'), 'wx+');
      const controller = new AbortController();
      const child = spawn(
        'ffmpeg',
        [
          '-v',
          'error',
          '-nostdin',
          '-probesize',
          '32768',
          '-analyzeduration',
          '100000',
          '-protocol_whitelist',
          'pipe',
          '-format_whitelist',
          'mov',
          '-i',
          'pipe:0',
          '-map',
          '0:v:0',
          '-map',
          '0:a:0',
          '-stats_period',
          '0.05',
          '-progress',
          'pipe:1',
          '-f',
          'null',
          '-',
        ],
        { stdio: ['pipe', 'pipe', 'pipe'], timeout: 10_000, killSignal: 'SIGKILL' },
      );
      const exited = once(child, 'close');
      let sourceComplete = false;
      let decodedBeforeComplete = false;
      let progress = '';
      let stderr = '';
      child.stderr.on('data', (chunk: Buffer) => {
        stderr = (stderr + chunk.toString()).slice(-2048);
      });
      child.stdout.on('data', (chunk: Buffer) => {
        progress = (progress + chunk.toString()).slice(-4096);
        if (/frame=\s*[1-9]\d*/.test(progress) && !sourceComplete) decodedBeforeComplete = true;
      });
      try {
        await file.truncate(bytes.length);
        await file.write(bytes, 0, initialBytes, 0);
        await pipeline(
          Readable.from(
            verifiedPreparationStream(
              file,
              {
                fileSize: bytes.length,
                pieceSize,
                pieceHashes: hashes,
              },
              {
                signal: controller.signal,
                pieceTimeoutMs: 5000,
                pollMs: 10,
                clock: {
                  now: () => performance.now(),
                  async wait(milliseconds, signal) {
                    await delay(milliseconds, undefined, { signal });
                    if (decodedBeforeComplete && !sourceComplete) {
                      await file.write(
                        bytes,
                        initialBytes,
                        bytes.length - initialBytes,
                        initialBytes,
                      );
                      sourceComplete = true;
                    }
                  },
                },
              },
            ),
          ),
          child.stdin,
          { signal: controller.signal },
        );
        const [code] = await exited;
        expect(code, stderr).toBe(0);
        expect(decodedBeforeComplete).toBe(true);
        expect(sourceComplete).toBe(true);
        expect(progress).toContain('progress=end');
      } finally {
        controller.abort();
        child.kill('SIGKILL');
        await Promise.allSettled([exited]);
        await file.close();
      }
    } finally {
      await rm(directory, { recursive: true, force: true });
    }
  }, 30_000);
});
