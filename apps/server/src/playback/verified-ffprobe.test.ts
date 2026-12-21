import type { ChildProcess } from 'node:child_process';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import { expect, it, vi } from 'vitest';
import { createVerifiedFfprobe, MAX_PROBE_PREFIX_BYTES } from './verified-ffprobe.js';
import { frontIndexedMp4Prefix } from './verified-generation-probe.js';

const output = JSON.stringify({
  format: { duration: '10.5' },
  streams: [
    { codec_type: 'video', codec_name: 'h264', width: 1280, height: 720 },
    { codec_type: 'audio', codec_name: 'aac', tags: { language: 'fra' } },
  ],
});
type Execute = NonNullable<Parameters<typeof createVerifiedFfprobe>[1]>;

function boundary() {
  const pipe = new PassThrough();
  const input: Buffer[] = [];
  pipe.on('data', (bytes: Buffer) => {
    input.push(Buffer.from(bytes));
  });
  const child = Object.assign(new EventEmitter(), {
    stdin: pipe as PassThrough | null,
    kill: vi.fn(() => true),
  });
  let resolve: (value: { stdout: string; stderr: string }) => void = () => undefined;
  let reject: (error: Error) => void = () => undefined;
  const execution = Object.assign(
    new Promise<{ stdout: string; stderr: string }>((yes, no) => {
      resolve = yes;
      reject = no;
    }),
    { child: child as unknown as ChildProcess },
  );
  const execute = vi.fn((...args: readonly unknown[]) => {
    expect(args).toHaveLength(3);
    return execution;
  });
  return {
    child,
    pipe,
    input,
    execute,
    probe: createVerifiedFfprobe('ffprobe', execute as unknown as Execute),
    succeed: (stdout = output) => resolve({ stdout, stderr: '' }),
    fail: reject,
    close: () => {
      child.emit('close', 0, null);
    },
  };
}

it('uses private stdin, fixed pipe-only MP4 arguments and bounded process options', async () => {
  const h = boundary();
  const signal = new AbortController().signal;
  const bytes = Buffer.from('verified movie bytes');
  const pending = h.probe(bytes, signal);
  bytes.fill(0);
  expect(Buffer.concat(h.input).toString()).toBe('verified movie bytes');
  expect(h.execute).toHaveBeenCalledWith(
    'ffprobe',
    [
      '-v',
      'error',
      '-print_format',
      'json',
      '-show_format',
      '-show_streams',
      '-protocol_whitelist',
      'pipe',
      '-format_whitelist',
      'mov',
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
  h.succeed();
  h.close();
  expect(await pending).toEqual({
    durationSec: 11,
    streams: [
      { type: 'video', codec: 'h264', width: 1280, height: 720, language: null },
      { type: 'audio', codec: 'aac', width: null, height: null, language: 'fra' },
    ],
  });
});

it('retains the operation until actual child close after an early execution rejection', async () => {
  const h = boundary();
  const pending = h.probe(Buffer.from('verified'), new AbortController().signal);
  let settled = false;
  const observed = pending.then(
    () => {
      settled = true;
    },
    (error: unknown) => {
      settled = true;
      expect(error).toEqual(new Error('Verified media probe unavailable'));
    },
  );
  h.fail(new Error('private child details must not escape'));
  await Promise.resolve();
  await Promise.resolve();
  expect(settled).toBe(false);
  expect(h.child.kill).toHaveBeenCalledWith('SIGKILL');
  h.close();
  await observed;
  expect(settled).toBe(true);
});

it('withdraws successful late metadata after caller cancellation and still drains the child', async () => {
  const h = boundary();
  const abort = new AbortController();
  const pending = h.probe(Buffer.from('verified'), abort.signal);
  const refused = expect(pending).rejects.toThrow('Verified media probe unavailable');
  h.succeed();
  await Promise.resolve();
  abort.abort();
  h.close();
  await refused;
});

it.each([
  null,
  [],
  { streams: 'wrong' },
  { streams: Array.from({ length: 129 }, () => ({})) },
  { streams: [{ codec_type: [] }] },
  { streams: [{ width: -1 }] },
  { streams: [{ tags: { language: '\u0000' } }] },
  { streams: [{ disposition: { attached_pic: 2 } }] },
])('rejects malformed or over-budget stream metadata %#', async (value) => {
  const h = boundary();
  const pending = h.probe(Buffer.from('verified'), new AbortController().signal);
  const refused = expect(pending).rejects.toThrow('Verified media probe unavailable');
  h.succeed(JSON.stringify(value));
  h.close();
  await refused;
});

it.each(['{invalid json', ' '.repeat(4 * 1024 * 1024 + 1)])(
  'rejects invalid or oversized raw output %#',
  async (raw) => {
    const h = boundary();
    const pending = h.probe(Buffer.from('verified'), new AbortController().signal);
    const refused = expect(pending).rejects.toThrow('Verified media probe unavailable');
    h.succeed(raw);
    h.close();
    await refused;
  },
);

it('refuses absent stdin and invalid input budgets before publishing metadata', async () => {
  const h = boundary();
  await expect(h.probe(new Uint8Array(), new AbortController().signal)).rejects.toThrow('budget');
  await expect(
    h.probe(new Uint8Array(MAX_PROBE_PREFIX_BYTES + 1), new AbortController().signal),
  ).rejects.toThrow('budget');
  expect(h.execute).not.toHaveBeenCalled();
  h.child.stdin = null;
  const pending = h.probe(Buffer.from('verified'), new AbortController().signal);
  const refused = expect(pending).rejects.toThrow('Verified media probe unavailable');
  h.succeed();
  h.close();
  await refused;
});

it('accepts metadata-only EPIPE but refuses other input-pipe failures', async () => {
  for (const code of ['EPIPE', 'EIO']) {
    const h = boundary();
    const pending = h.probe(Buffer.from('verified'), new AbortController().signal);
    const observed =
      code === 'EPIPE'
        ? expect(pending).resolves.toMatchObject({ durationSec: 11 })
        : expect(pending).rejects.toThrow('Verified media probe unavailable');
    h.pipe.emit('error', Object.assign(new Error('synthetic pipe failure'), { code }));
    h.succeed();
    h.close();
    await observed;
  }
});

function box(type: string, content = Buffer.alloc(0)): Buffer {
  const bytes = Buffer.alloc(8 + content.length);
  bytes.writeUInt32BE(bytes.length);
  bytes.write(type, 4, 4, 'latin1');
  content.copy(bytes, 8);
  return bytes;
}
const ftyp = box('ftyp', Buffer.from('isom\0\0\0\0'));
const moov = box('moov', Buffer.from('x'));

it('requires complete front box framing rather than a moov substring or truncated EOF', () => {
  expect(frontIndexedMp4Prefix(Buffer.concat([ftyp, moov]))).toBe(true);
  for (const bytes of [
    moov,
    Buffer.concat([ftyp, box('free', Buffer.from('moov'))]),
    Buffer.concat([ftyp, box('mdat'), moov]),
    Buffer.concat([ftyp, moov.subarray(0, -1)]),
    Buffer.concat([ftyp, ftyp, moov]),
    Buffer.concat([box('ftyp', Buffer.from('qt  \0\0\0\0')), moov]),
    Buffer.concat([ftyp, Buffer.from([0, 0, 0, 0]), Buffer.from('moov'), Buffer.from('x')]),
    Buffer.alloc(MAX_PROBE_PREFIX_BYTES + 1),
  ])
    expect(frontIndexedMp4Prefix(bytes)).toBe(false);
});

it('checks 64-bit box sizes and the finite top-level box count', () => {
  const wide = Buffer.alloc(17);
  wide.writeUInt32BE(1);
  wide.write('moov', 4);
  wide.writeBigUInt64BE(17n, 8);
  expect(frontIndexedMp4Prefix(Buffer.concat([ftyp, wide]))).toBe(true);
  wide.writeBigUInt64BE(BigInt(Number.MAX_SAFE_INTEGER) + 1n, 8);
  expect(frontIndexedMp4Prefix(Buffer.concat([ftyp, wide]))).toBe(false);
  expect(frontIndexedMp4Prefix(Buffer.concat([ftyp, wide.subarray(0, 12)]))).toBe(false);
  expect(
    frontIndexedMp4Prefix(
      Buffer.concat([ftyp, ...Array.from({ length: 4096 }, () => box('free')), moov]),
    ),
  ).toBe(false);
});
