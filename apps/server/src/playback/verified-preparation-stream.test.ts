import { createHash } from 'node:crypto';
import { mkdtemp, open, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { createVerifiedPreparationReader } from '../retrieval/verified-ranges.js';
import {
  PreparationPieceTimeout,
  verifiedPreparationStream,
} from './verified-preparation-stream.js';

const reference = Buffer.from('abcdefghijklmn');
const layout = {
  fileSize: reference.length,
  pieceSize: 4,
  pieceHashes: ['abcd', 'efgh', 'ijkl', 'mn'].map((piece) =>
    createHash('sha1').update(piece).digest('hex'),
  ),
};

function fixture(initial = reference, onWait = () => {}) {
  const state = { bytes: Buffer.from(initial), now: 0, reads: 0, waits: 0 };
  const controller = new AbortController();
  const file = {
    async read(buffer: Buffer, offset: number, length: number, position: number) {
      state.reads += 1;
      return { bytesRead: state.bytes.copy(buffer, offset, position, position + length) };
    },
  };
  const options = {
    signal: controller.signal,
    pieceTimeoutMs: 30,
    pollMs: 10,
    clock: {
      now: () => state.now,
      async wait(ms: number, signal: AbortSignal) {
        signal.throwIfAborted();
        state.now += ms;
        state.waits += 1;
        onWait();
      },
    },
  };
  return { state, controller, file, options };
}

async function collect(stream: AsyncIterable<Buffer>) {
  const chunks: Buffer[] = [];
  for await (const bytes of stream) chunks.push(bytes);
  return Buffer.concat(chunks);
}

describe('verified progressive input', () => {
  it('delivers the exact complete bytes including the short final piece', async () => {
    const { file, options, state } = fixture();
    expect(await collect(verifiedPreparationStream(file, layout, options))).toEqual(reference);
    expect(state.reads).toBe(4);
    expect(state.waits).toBe(0);
  });

  it('waits for growth on the same source and resumes with the missing verified piece', async () => {
    const source = fixture(reference.subarray(0, 4), () => {
      source.state.bytes = Buffer.from(reference);
    });
    expect(await collect(verifiedPreparationStream(source.file, layout, source.options))).toEqual(
      reference,
    );
    expect(source.state.waits).toBe(1);
  });

  it('does not emit preallocated zeros or corrupted pieces and fails with a bounded timeout', async () => {
    for (const bytes of [Buffer.alloc(reference.length), Buffer.from('ABCD')]) {
      const { file, options, state } = fixture(bytes);
      const stream = verifiedPreparationStream(file, layout, options);
      await expect(stream.next()).rejects.toBeInstanceOf(PreparationPieceTimeout);
      expect(state.now).toBe(30);
      expect(state.waits).toBe(3);
    }
  });

  it('keeps valid prefix delivery separate from a missing suffix timeout', async () => {
    const { file, options } = fixture(reference.subarray(0, 4));
    const stream = verifiedPreparationStream(file, layout, options);
    expect((await stream.next()).value).toEqual(Buffer.from('abcd'));
    await expect(stream.next()).rejects.toBeInstanceOf(PreparationPieceTimeout);
  });

  it('retries corruption only until a fresh buffer matches the admitted hash', async () => {
    const source = fixture(Buffer.alloc(reference.length), () => {
      source.state.bytes = Buffer.from(reference);
    });
    expect(await collect(verifiedPreparationStream(source.file, layout, source.options))).toEqual(
      reference,
    );
  });

  it('obeys backpressure and releases the iterator without reading ahead', async () => {
    const { file, options, state } = fixture();
    const stream = verifiedPreparationStream(file, layout, options);
    expect(state.reads).toBe(0);
    await stream.next();
    expect(state.reads).toBe(1);
    await stream.return();
    expect(state.reads).toBe(1);
    expect(state.waits).toBe(0);
  });

  it('takes a metadata snapshot before delivering the first piece', async () => {
    const input = { ...layout, pieceHashes: [...layout.pieceHashes] };
    const { file, options } = fixture();
    const stream = verifiedPreparationStream(file, input, options);
    await stream.next();
    input.pieceHashes.fill('0'.repeat(40));
    input.fileSize = 1000;
    input.pieceSize = 1;
    expect(await collect(stream)).toEqual(reference.subarray(4));
  });

  it('stops before reads when already cancelled and while waiting for a piece', async () => {
    const before = fixture();
    before.controller.abort(new Error('cancelled before read'));
    await expect(
      collect(verifiedPreparationStream(before.file, layout, before.options)),
    ).rejects.toThrow('cancelled before read');
    expect(before.state.reads).toBe(0);
    const during = fixture(Buffer.alloc(0), () =>
      during.controller.abort(new Error('cancelled wait')),
    );
    await expect(
      collect(verifiedPreparationStream(during.file, layout, during.options)),
    ).rejects.toThrow('cancelled wait');
    expect(during.state.reads).toBe(1);
  });

  it('propagates file failures without treating them as an end of media', async () => {
    const { options } = fixture();
    const file = {
      async read(): Promise<never> {
        throw new Error('device unavailable');
      },
    };
    await expect(collect(verifiedPreparationStream(file, layout, options))).rejects.toThrow(
      'device unavailable',
    );
  });

  it.each([
    { pollMs: 0 },
    { pieceTimeoutMs: 0 },
    { pieceTimeoutMs: 60_001 },
    { pollMs: 31 },
    { pollMs: NaN },
    { pieceTimeoutMs: Infinity },
  ])('rejects invalid wait bounds before any file read %j', async (change) => {
    const { file, options, state } = fixture();
    await expect(
      collect(verifiedPreparationStream(file, layout, { ...options, ...change })),
    ).rejects.toThrow(RangeError);
    expect(state.reads).toBe(0);
  });

  it('rejects malformed metadata before reading and bounds piece indexes', async () => {
    const { file, options, state } = fixture();
    await expect(
      collect(verifiedPreparationStream(file, { ...layout, fileSize: 0 }, options)),
    ).rejects.toThrow(RangeError);
    const reader = createVerifiedPreparationReader(layout);
    for (const index of [-1, 4, NaN, 0.5])
      await expect(reader.read(file, index)).rejects.toThrow(RangeError);
    expect(state.reads).toBe(0);
  });

  it('returns the hashed buffer unchanged after the underlying file is overwritten', async () => {
    const directory = await mkdtemp(join(tmpdir(), 'popcorntv-stream-'));
    try {
      const file = await open(join(directory, 'payload'), 'wx+');
      try {
        await file.write(reference, 0, reference.length, 0);
        const { options } = fixture();
        const stream = verifiedPreparationStream(file, layout, options);
        const first = (await stream.next()).value;
        await file.write(Buffer.from('XXXX'), 0, 4, 0);
        expect(first).toEqual(Buffer.from('abcd'));
        expect(await collect(stream)).toEqual(reference.subarray(4));
      } finally {
        await file.close();
      }
    } finally {
      await rm(directory, { recursive: true, force: true });
    }
  });
});
