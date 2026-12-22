import { execFile } from 'node:child_process';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { localInputArgs } from '../ffmpeg-input.js';
import { createKeyframeProbe, keyframeArgs, parseFramecrc } from './keyframe-probe.js';

// The FFmpeg process is the boundary: the callback form of execFile is replaced by a double.
vi.mock('node:child_process', () => ({ execFile: vi.fn() }));
const exec = vi.mocked(execFile) as unknown as ReturnType<typeof vi.fn>;
type Done = (error: Error | null, result?: { stdout: string }) => void;

function ffmpegPrints(stdout: string): void {
  exec.mockImplementationOnce((_file: string, _args: string[], _options: object, done: Done) => {
    done(null, { stdout });
  });
}

afterEach(() => {
  vi.resetAllMocks();
});

const HEADER = '#software: Lavf62.3.100\n#tb 0: 1/1000\n#media_type 0: video\n';

describe('parseFramecrc', () => {
  it('returns the video packet pts in seconds, not its dts', () => {
    const output = `${HEADER}0,      39960,      40001,       41,     9261, 0x1cc1ab7a\n`;

    expect(parseFramecrc(output)).toBe(40.001);
  });

  it('returns the earliest pts over every stream, each in its own time base', () => {
    const output = [
      '#tb 0: 1/90000',
      '#tb 1: 1/48000',
      '1,     326880,     326880,     1024,      371, 0x0', // audio at 6.81 s leads
      '0,     891000,     898506,     3750,     9261, 0x0', // video keyframe at 9.983 s
      '',
    ].join('\n');

    expect(parseFramecrc(output)).toBeCloseTo(6.81, 6);
  });

  it('applies a non-millisecond time base', () => {
    expect(parseFramecrc('#tb 0: 1001/24000\n0, 960, 960, 1, 10, 0x0\n')).toBeCloseTo(40.04, 6);
  });

  it('never returns a negative time', () => {
    expect(parseFramecrc('#tb 0: 1/1000\n0, -84, -42, 1, 10, 0x0\n')).toBe(0);
  });

  it.each([
    ['no packet', HEADER],
    ['no time base', '0, 1, 1, 1, 1, 0x0\n'],
    ['a zero denominator', '#tb 0: 1/0\n0, 1, 1, 1, 1, 0x0\n'],
    ['only a packet without pts', '#tb 0: 1/1000\n0, 5000, -9223372036854775808, 1, 1, 0x0\n'],
    ['a packet of a stream without time base', '#tb 0: 1/1000\n1, 5, 5, 1, 1, 0x0\n'],
  ])('returns null with %s', (_case, output) => {
    expect(parseFramecrc(output)).toBeNull();
  });
});

describe('keyframeArgs', () => {
  it('seeks before the confined input and maps video only without an audio track', () => {
    const args = keyframeArgs('/media/film.mkv', 40, null);

    expect(args.indexOf('-ss')).toBeLessThan(args.indexOf('-i'));
    expect(args[args.indexOf('-ss') + 1]).toBe('40');
    expect(args).toContain('-copyts');
    expect(args).toContain('-start_at_zero');
    const confined = args.indexOf('-protocol_whitelist');
    expect(args.slice(confined, confined + 4)).toEqual(localInputArgs());
    expect(confined).toBeLessThan(args.indexOf('-i'));
    expect(args.filter((arg) => arg === '-map')).toHaveLength(1);
    expect(args).toContain('0:V:0');
    expect(args.slice(-3)).toEqual(['-f', 'framecrc', '-']);
  });

  it('adds the same audio map as the session when an audio track is selected', () => {
    const args = keyframeArgs('/media/film.mkv', 0, 2);

    expect(args.filter((arg) => arg === '-map')).toHaveLength(2);
    expect(args).toContain('0:a:2');
  });

  it('keeps a dash-led path as the value of -i, never as an option', () => {
    const args = keyframeArgs('-evil.mkv', 1.5, 0);

    expect(args[args.indexOf('-i') + 1]).toBe('-evil.mkv');
    expect(args[args.indexOf('-ss') + 1]).toBe('1.5');
  });

  it('allows audio track 0, which is not the same as no audio', () => {
    expect(keyframeArgs('/m.mkv', 0, 0)).toContain('0:a:0');
  });
});

describe('createKeyframeProbe', () => {
  it('runs FFmpeg bounded in time and output, and returns the first packet time', async () => {
    ffmpegPrints('#tb 0: 1/1000\n0, 40000, 40001, 41, 9261, 0x1\n');

    const start = await createKeyframeProbe('/usr/bin/ffmpeg')('/media/film.mkv', 40, null);

    expect(start).toBe(40.001);
    expect(exec).toHaveBeenCalledTimes(1);
    const [file, args, options] = exec.mock.calls[0] ?? [];
    expect(file).toBe('/usr/bin/ffmpeg');
    expect(args).toEqual(keyframeArgs('/media/film.mkv', 40, null));
    expect(options).toEqual({ timeout: 10_000, killSignal: 'SIGKILL', maxBuffer: 64 * 1024 });
  });

  it('passes the audio track to the seek so audio leading the keyframe is counted', async () => {
    ffmpegPrints(
      '#tb 0: 1/90000\n#tb 1: 1/48000\n1, 1, 326880, 1024, 371, 0x0\n0, 1, 898506, 3750, 1, 0x0\n',
    );

    const start = await createKeyframeProbe('ffmpeg')('/media/film.ts', 9, 1);

    expect(start).toBeCloseTo(6.81, 6);
    expect(exec.mock.calls[0]?.[1]).toContain('0:a:1');
  });

  it('rejects when FFmpeg prints no video packet after the seek', async () => {
    ffmpegPrints('#tb 0: 1/1000\n');

    await expect(createKeyframeProbe('ffmpeg')('/media/film.mkv', 9999, null)).rejects.toThrow(
      'no video packet after the seek',
    );
  });

  it.each([
    ['exits with an error', new Error('Command failed: exit 1')],
    ['times out', Object.assign(new Error('timed out'), { killed: true, signal: 'SIGKILL' })],
    [
      'overflows its output buffer',
      Object.assign(new Error('maxBuffer exceeded'), { code: 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER' }),
    ],
  ])('rejects with the process failure when FFmpeg %s', async (_name, failure) => {
    exec.mockImplementationOnce((_file: string, _args: string[], _options: object, done: Done) => {
      done(failure);
    });

    await expect(createKeyframeProbe('ffmpeg')('/media/film.mkv', 1, null)).rejects.toBe(failure);
  });
});
