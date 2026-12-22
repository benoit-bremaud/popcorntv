import { execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { createVerifiedFfprobe } from './verified-ffprobe.js';
import { frontIndexedMp4Prefix } from './verified-generation-probe.js';

describe.runIf(process.env['FFMPEG_IT'] === '1')('verified prefix with actual FFprobe', () => {
  it('reads front metadata from a partial synthetic MP4 through stdin', async () => {
    const directory = await mkdtemp(join(tmpdir(), 'popcorntv-verified-probe-'));
    try {
      const path = join(directory, 'fixture.mp4');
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
          '-c:a',
          'aac',
          '-metadata:s:a:0',
          'language=fra',
          '-movflags',
          '+faststart',
          path,
        ],
        { timeout: 30_000, maxBuffer: 2 * 1024 * 1024 },
      );
      const complete = await readFile(path);
      const prefix = complete.subarray(0, Math.floor(complete.length / 2));
      expect(frontIndexedMp4Prefix(prefix)).toBe(true);
      const metadata = await createVerifiedFfprobe('ffprobe')(prefix, new AbortController().signal);
      expect(metadata.durationSec).toBe(10);
      expect(metadata.streams).toEqual(
        expect.arrayContaining([
          expect.objectContaining({ type: 'video', codec: 'h264', width: 320, height: 180 }),
          expect.objectContaining({ type: 'audio', codec: 'aac', language: 'fra' }),
        ]),
      );
    } finally {
      await rm(directory, { recursive: true, force: true });
    }
  }, 45_000);
});
