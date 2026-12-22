import type { spawn } from 'node:child_process';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import { expect, it, vi } from 'vitest';
import { createVerifiedCaptionExtractor } from './verified-caption-extractor.js';
import type { TranscodeInput } from './transcoder.js';

function fixture() {
  const child = Object.assign(new EventEmitter(), {
    stdin: new PassThrough(),
    stdout: new PassThrough(),
    stderr: new PassThrough(),
    kill: vi.fn(() => true),
  });
  child.stdin.resume();
  const execute = vi.fn(() => child);
  const extract = createVerifiedCaptionExtractor('ffmpeg', execute as unknown as typeof spawn);
  const input: TranscodeInput = async (destination) => {
    await new Promise<void>((resolve, reject) => {
      destination.once('error', reject);
      destination.end('verified', resolve);
    });
  };
  return { child, execute, extract, input };
}

it('extracts one fixed subtitle stream only after verified EOF and child close', async () => {
  const h = fixture();
  const pending = h.extract(h.input, 2, new AbortController().signal);
  h.child.stdout.write('WEBVTT\n\n');
  await vi.waitFor(() => expect(h.child.stdin.writableFinished).toBe(true));
  h.child.emit('close', 0);
  expect(await pending).toBe('WEBVTT\n\n');
  expect(h.execute).toHaveBeenCalledWith(
    'ffmpeg',
    expect.arrayContaining(['-protocol_whitelist', 'pipe', '-i', 'pipe:0', '0:s:2', 'pipe:1']),
    { shell: false, stdio: ['pipe', 'pipe', 'pipe'] },
  );
  expect(h.child.kill).not.toHaveBeenCalled();
});

it('retains failed extraction until both the private feeder and child actually settle', async () => {
  const h = fixture();
  const abort = new AbortController();
  let release: () => void = () => undefined;
  const input: TranscodeInput = () =>
    new Promise<void>((resolve) => {
      release = resolve;
    });
  const pending = h.extract(input, 0, abort.signal);
  const refused = expect(pending).rejects.toThrow('Verified caption extraction unavailable');
  let settled = false;
  void pending.catch(() => {
    settled = true;
  });
  abort.abort();
  expect(h.child.kill).toHaveBeenCalledExactlyOnceWith('SIGKILL');
  h.child.emit('close', 1);
  await Promise.resolve();
  expect(settled).toBe(false);
  release();
  await refused;
});

it.each(['overflow', 'encoding', 'child', 'source'] as const)(
  'rejects %s failures',
  async (failure) => {
    const h = fixture();
    const input: TranscodeInput =
      failure === 'source'
        ? async () => {
            throw new Error('Unverified piece');
          }
        : h.input;
    const pending = h.extract(input, 0, new AbortController().signal);
    const refused = expect(pending).rejects.toThrow();
    if (failure === 'overflow') h.child.stdout.write(Buffer.alloc(1024 * 1024 + 1));
    if (failure === 'encoding') h.child.stdout.write(Buffer.from([0xff]));
    await Promise.resolve();
    await Promise.resolve();
    h.child.emit('close', failure === 'child' ? 1 : 0);
    await refused;
  },
);

it.each([-1, 128, 0.5])(
  'rejects an invalid stream index before starting FFmpeg: %s',
  async (index) => {
    const h = fixture();
    await expect(h.extract(h.input, index, new AbortController().signal)).rejects.toThrow(
      'Invalid subtitle stream',
    );
    expect(h.execute).not.toHaveBeenCalled();
  },
);
