import { execFileSync } from 'node:child_process';
import { copyFile, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { versionVerdict } from '@popcorntv/shared';
import { createSourceAdmission } from './source-admission.js';

/** Real process contract on generated/local bytes only; included by `just check`. */
describe.runIf(process.env['FFMPEG_IT'] === '1')('source admission with confined ffprobe', () => {
  let root: string;
  let fixture: string;
  const admit = createSourceAdmission('ffprobe');

  beforeAll(async () => {
    fixture = await mkdtemp(join(tmpdir(), 'pctv-admission-fixture-'));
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
        'color=size=1280x720:duration=1',
        '-f',
        'lavfi',
        '-i',
        'sine=duration=1',
        '-c:v',
        'libx264',
        '-threads:v',
        '1',
        '-c:a',
        'aac',
        '-metadata:s:a:0',
        'language=fra',
        '-y',
        join(fixture, 'film.mkv'),
      ],
      { timeout: 30_000 },
    );
  });

  afterAll(async () => {
    await rm(fixture, { recursive: true, force: true });
  });

  async function snapshot(): Promise<void> {
    root = await mkdtemp(join(tmpdir(), 'pctv-admission-real-'));
    await copyFile(join(fixture, 'film.mkv'), join(root, 'film.mkv'));
  }

  it.each([
    ['srt', '1\n00:00:00,000 --> 00:00:00,800\nBonjour\n'],
    ['vtt', 'WEBVTT\n\n00:00.000 --> 00:00.800\nBonjour\n'],
  ])(
    'admits a real video and %s sidecar and produces a conforming verdict',
    async (extension, content) => {
      await snapshot();
      try {
        await writeFile(join(root, `film.fr.${extension}`), content);

        const result = await admit(
          root,
          [
            { path: 'film.mkv' },
            { path: `film.fr.${extension}`, subtitle: { videoPath: 'film.mkv', language: 'fr' } },
          ],
          'fr',
        );

        if (result.state !== 'accepted') throw new Error(`source rejected: ${result.reason}`);
        expect(result.videos).toHaveLength(1);
        expect(versionVerdict(result.videos[0]!.evidence)).toEqual({
          state: 'conforming',
          reasons: [],
        });
      } finally {
        await rm(root, { recursive: true, force: true });
      }
    },
  );

  it.each(['mkv', 'srt', 'vtt'])('rejects a concat list disguised as .%s', async (extension) => {
    await snapshot();
    try {
      await writeFile(join(root, `list.${extension}`), "ffconcat version 1.0\nfile 'film.mkv'\n");

      expect(
        await admit(root, [{ path: 'film.mkv' }, { path: `list.${extension}` }], 'fr'),
      ).toEqual({ state: 'rejected', reason: 'probe_failed' });
    } finally {
      await rm(root, { recursive: true, force: true });
    }
  });

  it('rejects invalid media bytes without leaking process stderr', async () => {
    await snapshot();
    try {
      await writeFile(join(root, 'film.mkv'), 'invalid fixture bytes');

      expect(await admit(root, [{ path: 'film.mkv' }], 'en')).toEqual({
        state: 'rejected',
        reason: 'probe_failed',
      });
    } finally {
      await rm(root, { recursive: true, force: true });
    }
  });
});
