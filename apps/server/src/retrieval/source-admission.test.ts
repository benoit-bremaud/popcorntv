import { execFileSync } from 'node:child_process';
import { link, mkdir, mkdtemp, readFile, rename, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { rankVersions, versionVerdict } from '@popcorntv/shared';
import type { StreamInfo } from '@popcorntv/shared';
import type { ProbeResult } from '../library/ffprobe.js';
import { admitSource } from './source-admission.js';
import type { SourceFile } from './source-admission.js';

const streams: readonly StreamInfo[] = [
  { type: 'video', codec: 'h264', width: 1280, height: 720, language: null },
  { type: 'audio', codec: 'aac', width: null, height: null, language: 'eng' },
  { type: 'audio', codec: 'aac', width: null, height: null, language: 'fre' },
];
const videoResult: ProbeResult = { durationSec: 10, streams };
const subtitleResult: ProbeResult = {
  durationSec: null,
  streams: [{ type: 'subtitle', codec: 'subrip', width: null, height: null, language: null }],
};

describe('whole-source admission', () => {
  let root: string;
  let probes: {
    video: ReturnType<typeof vi.fn<(path: string) => Promise<ProbeResult>>>;
    subtitle: ReturnType<typeof vi.fn<(path: string) => Promise<ProbeResult>>>;
  };

  beforeEach(async () => {
    root = await mkdtemp(join(tmpdir(), 'pctv-admission-'));
    probes = { video: vi.fn(async () => videoResult), subtitle: vi.fn(async () => subtitleResult) };
    await writeFile(join(root, 'film.mkv'), 'synthetic video bytes');
  });

  afterEach(async () => {
    await rm(root, { recursive: true, force: true });
  });

  it('probes every file and associates external subtitles only with their declared video', async () => {
    await mkdir(join(root, 'subs'));
    await writeFile(join(root, 'subs/film.fr.srt'), 'synthetic subtitles');
    await writeFile(join(root, 'other.mp4'), 'other video');
    const inspected: string[] = [];
    probes.video.mockImplementation(async (path) => {
      const bytes = await readFile(path, 'utf8');
      inspected.push(bytes);
      return bytes === 'synthetic video bytes'
        ? videoResult
        : {
            ...videoResult,
            streams: streams.filter((s) => s.language !== 'fre'),
          };
    });
    probes.subtitle.mockImplementation(async (path) => {
      inspected.push(await readFile(path, 'utf8'));
      return subtitleResult;
    });
    const manifest: SourceFile[] = [
      { path: 'film.mkv' },
      { path: 'other.mp4' },
      { path: 'subs/film.fr.srt', subtitle: { videoPath: 'film.mkv', language: 'fr' } },
    ];

    const result = await admitSource(root, manifest, 'en', probes);

    expect(result.state).toBe('accepted');
    expect(probes.video).toHaveBeenCalledTimes(2);
    expect(probes.subtitle).toHaveBeenCalledTimes(1);
    expect(inspected.sort()).toEqual([
      'other video',
      'synthetic subtitles',
      'synthetic video bytes',
    ]);
    if (result.state !== 'accepted') throw new Error('source rejected');
    const verdicts = result.videos.map((v) => ({
      path: v.path,
      verdict: versionVerdict(v.evidence),
      measuredBytesPerSec: 1,
      peers: 1,
    }));
    expect(rankVersions(verdicts).selected?.path).toBe('film.mkv');
    expect(verdicts.find((v) => v.path === 'other.mp4')?.verdict.reasons).toEqual([
      'missing_french_audio',
      'missing_french_subtitles',
    ]);
  });

  it.each(['readme.txt', 'install.exe', 'cover.jpg', 'playlist.m3u8', 'track.mp3', 'film.ass'])(
    'rejects a whole manifest containing %s before probing',
    async (path) => {
      const result = await admitSource(root, [{ path: 'film.mkv' }, { path }], 'en', probes);

      expect(result).toEqual({ state: 'rejected', reason: 'unsupported_file' });
      expect(probes.video).not.toHaveBeenCalled();
    },
  );

  it('rejects an undeclared file on disk, even when all declared files are acceptable', async () => {
    await writeFile(join(root, 'extra.exe'), 'not executable');

    expect(await admitSource(root, [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'unsupported_file',
    });
    expect(probes.video).not.toHaveBeenCalled();
  });

  it('rejects lossy UTF-8 filename aliases instead of probing one inode twice', async () => {
    await writeFile(
      Buffer.concat([Buffer.from(root + '/'), Buffer.from([0xff]), Buffer.from('.mkv')]),
      'unprobed bytes',
    );
    await writeFile(join(root, '\ufffd.mkv'), 'decoding alias bytes');

    expect(
      await admitSource(
        root,
        [{ path: 'film.mkv' }, { path: '\ufffd.mkv' }, { path: 'missing.mkv' }],
        'en',
        probes,
      ),
    ).toEqual({ state: 'rejected', reason: 'invalid_inventory' });
  });

  it('preserves valid non-ASCII filenames without lossy decoding', async () => {
    await rename(join(root, 'film.mkv'), join(root, 'été-映画.mkv'));

    const result = await admitSource(root, [{ path: 'été-映画.mkv' }], 'en', probes);

    if (result.state !== 'accepted') throw new Error('source rejected');
    expect(result.videos.map((v) => v.path)).toEqual(['été-映画.mkv']);
  });

  it('accepts exactly eight nested directories', async () => {
    const nested = 'a/b/c/d/e/f/g/h/film.mkv';
    await mkdir(join(root, 'a/b/c/d/e/f/g/h'), { recursive: true });
    await rename(join(root, 'film.mkv'), join(root, nested));

    expect((await admitSource(root, [{ path: nested }], 'en', probes)).state).toBe('accepted');
  });

  it.each(['extra.mp4', 'absent.mkv'])(
    'requires an exact match of local files and manifest (%s)',
    async (path) => {
      if (path === 'extra.mp4') await writeFile(join(root, path), 'extra video');
      const manifest =
        path === 'absent.mkv' ? [{ path: 'film.mkv' }, { path }] : [{ path: 'film.mkv' }];

      expect(await admitSource(root, manifest, 'en', probes)).toEqual({
        state: 'rejected',
        reason: 'inventory_mismatch',
      });
      expect(probes.video).not.toHaveBeenCalled();
    },
  );

  it.each([
    '../film.mkv',
    '/film.mkv',
    'a/../film.mkv',
    'a//film.mkv',
    'a\\film.mkv',
    'film\n.mkv',
    './film.mkv',
    '',
  ])('rejects invalid manifest path %j', async (path) => {
    expect(await admitSource(root, [{ path }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'invalid_inventory',
    });
  });

  it.each([
    [],
    [{ path: 'film.mkv' }, { path: 'film.mkv' }],
    Array.from({ length: 257 }, (_, i) => ({ path: `${i}.mkv` })),
    [{ path: 'film.mkv', subtitle: { videoPath: 'film.mkv', language: 'fr' } }],
    [
      { path: 'film.mkv' },
      { path: 'a.srt', subtitle: { videoPath: 'missing.mkv', language: 'fr' } },
    ],
    [{ path: 'film.mkv' }, { path: 'a.srt', subtitle: { videoPath: 'a.srt', language: 'fr' } }],
  ])(
    'rejects an empty, duplicated, oversized or invalidly associated inventory %#',
    async (...files) => {
      expect(await admitSource(root, files, 'en', probes)).toEqual({
        state: 'rejected',
        reason: 'invalid_inventory',
      });
    },
  );

  it('does not infer subtitle language from a filename', async () => {
    await writeFile(join(root, 'film.fr.srt'), 'subtitles');

    const result = await admitSource(
      root,
      [{ path: 'film.mkv' }, { path: 'film.fr.srt' }],
      'en',
      probes,
    );

    if (result.state !== 'accepted') throw new Error('source rejected');
    expect(versionVerdict(result.videos[0]!.evidence).reasons).toEqual([
      'missing_french_subtitles',
    ]);
  });

  it.each(['link', 'hardlink', 'directory-link', 'fifo', 'empty'])(
    'refuses unsafe filesystem object %s',
    async (kind) => {
      if (kind === 'link') await symlink('/etc/passwd', join(root, 'bad.mkv'));
      if (kind === 'hardlink') await link(join(root, 'film.mkv'), join(root, 'bad.mkv'));
      if (kind === 'directory-link') await symlink('/etc', join(root, 'nested'));
      if (kind === 'fifo') execFileSync('mkfifo', [join(root, 'bad.mkv')]);
      if (kind === 'empty') await writeFile(join(root, 'bad.mkv'), '');

      expect(
        await admitSource(root, [{ path: 'film.mkv' }, { path: 'bad.mkv' }], 'en', probes),
      ).toEqual({ state: 'rejected', reason: 'unsafe_file' });
    },
  );

  it('refuses symlinks in root components and a missing root', async () => {
    await symlink(root, join(root, 'alias'));

    expect(await admitSource(join(root, 'alias'), [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'unsafe_file',
    });
    expect(await admitSource(join(root, 'missing'), [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'unsafe_file',
    });
  });

  it.each(['/', '.', '/tmp/../tmp'])('refuses an unsafe root %s', async (path) => {
    expect(await admitSource(path, [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'unsafe_file',
    });
  });

  it('bounds directory nesting and entry count', async () => {
    await mkdir(join(root, 'a/b/c/d/e/f/g/h/i'), { recursive: true });
    expect(await admitSource(root, [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'invalid_inventory',
    });
    await rm(join(root, 'a'), { recursive: true });
    await Promise.all(
      Array.from({ length: 256 }, (_, i) => writeFile(join(root, `${i}.mkv`), 'bytes')),
    );
    expect(await admitSource(root, [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'invalid_inventory',
    });
  });

  it('redacts a probe failure and rejects the whole source', async () => {
    probes.video.mockRejectedValue(new Error('private filename and source credentials'));

    expect(await admitSource(root, [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'probe_failed',
    });
  });

  it('rejects a video extension whose probe has no real video', async () => {
    probes.video.mockResolvedValue(subtitleResult);

    expect(await admitSource(root, [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'invalid_media',
    });
  });

  it.each([{ streams: [] }, { streams }])(
    'rejects an empty or mixed-media subtitle probe %#',
    async ({ streams: subtitleStreams }) => {
      await writeFile(join(root, 'a.vtt'), 'subtitles');
      probes.subtitle.mockResolvedValue({ durationSec: null, streams: subtitleStreams });

      expect(
        await admitSource(root, [{ path: 'film.mkv' }, { path: 'a.vtt' }], 'en', probes),
      ).toEqual({ state: 'rejected', reason: 'invalid_media' });
    },
  );

  it('requires at least one video', async () => {
    await rm(join(root, 'film.mkv'));
    await writeFile(join(root, 'a.srt'), 'subtitles');

    expect(await admitSource(root, [{ path: 'a.srt' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'invalid_media',
    });
  });

  it('probes the held inode and rejects a source whose path changes during probing', async () => {
    probes.video.mockImplementation(async (path) => {
      await rename(join(root, 'film.mkv'), join(root, 'old.mkv'));
      await symlink('/etc/passwd', join(root, 'film.mkv'));
      expect(await readFile(path, 'utf8')).toBe('synthetic video bytes');
      return videoResult;
    });

    expect(await admitSource(root, [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'source_changed',
    });
  });

  it('rejects an in-place file mutation during probing', async () => {
    probes.video.mockImplementation(async () => {
      await writeFile(join(root, 'film.mkv'), 'changed bytes');
      return videoResult;
    });

    expect(await admitSource(root, [{ path: 'film.mkv' }], 'en', probes)).toEqual({
      state: 'rejected',
      reason: 'source_changed',
    });
  });
});
