import { createHash } from 'node:crypto';
import { Writable } from 'node:stream';
import { expect, it, vi } from 'vitest';
import type { CacheFiles } from '../retrieval/cache-files.js';
import type { CacheGeneration } from '../retrieval/cache-repository.js';
import { fingerprintPreparationLayout } from '../retrieval/verified-ranges.js';
import {
  createVerifiedGenerationInput,
  createVerifiedGenerationSource,
  VerifiedStartBufferPending,
} from './verified-generation-input.js';

const reference = Buffer.from('abcdefgh');
const layout = {
  fileSize: 8,
  pieceSize: 4,
  pieceHashes: ['abcd', 'efgh'].map((piece) => createHash('sha1').update(piece).digest('hex')),
};

function fixture() {
  const chunks: Buffer[] = [];
  const destination = new Writable({
    write(chunk: Buffer, _encoding, done) {
      chunks.push(Buffer.from(chunk));
      done();
    },
  });
  const row: CacheGeneration = {
    id: 'generation',
    attemptId: 'attempt',
    backend: 'qbittorrent',
    upstreamReference: 'owned-transfer',
    sourceId: 'source',
    layoutFingerprint: fingerprintPreparationLayout(layout),
    expectedBytes: 8,
    reservedBytes: 65536,
    cacheObject: {
      device: '1',
      inode: '2',
      birthtimeNs: '3',
      directoryInode: '4',
      directoryBirthtimeNs: '5',
    },
    reconciledEpoch: 'epoch',
    coverageRevision: 1,
    verifiedRanges: [{ start: 0, end: 8 }],
    lastOpenedAt: 0,
    lastPlayedAt: null,
    favourite: false,
    priority: 1,
  };
  const state = {
    bytes: Buffer.from(reference),
    current: true,
    closed: false,
    beforeRead: async () => {},
  };
  const cache = {
    isCurrent: () => state.current,
    pin: vi.fn(() => 'pin'),
    unpin: vi.fn(() => true),
  };
  const read = vi.fn(async (buffer: Buffer, offset: number, length: number, position: number) => {
    await state.beforeRead();
    return { bytesRead: state.bytes.copy(buffer, offset, position, position + length) };
  });
  const files: Pick<CacheFiles, 'read'> = {
    async read(_id, _expected, use) {
      try {
        return await use({ read });
      } finally {
        state.closed = true;
      }
    },
  };
  const deps = { cache, repository: { list: () => [row] }, files };
  const admission = { generationId: row.id, attemptId: row.attemptId, layout, startBufferBytes: 4 };
  return { deps, admission, row, state, read, cache, chunks, destination };
}

it('pins one immutable generation, rehashes readiness/delivery and closes before releasing', async () => {
  const h = fixture();
  h.cache.unpin.mockImplementation(() => {
    expect(h.state.closed).toBe(true);
    return true;
  });
  const input = createVerifiedGenerationInput(h.deps, h.admission);
  await input(h.destination, new AbortController().signal);
  expect(Buffer.concat(h.chunks)).toEqual(reference);
  expect(h.read).toHaveBeenCalledTimes(3);
  expect(h.cache.pin).toHaveBeenCalledWith(h.row.id, 'playback');
  expect(h.cache.unpin).toHaveBeenCalledWith(h.row.id, 'pin');
  await expect(input(h.destination, new AbortController().signal)).rejects.toThrow(
    'already consumed',
  );
});

it('rejects stale/foreign layout bindings before acquiring a descriptor or pin', async () => {
  for (const change of [
    { attemptId: 'other' },
    { layoutFingerprint: '0'.repeat(64) },
    { expectedBytes: 9 },
    { cacheObject: null },
  ]) {
    const h = fixture();
    Object.assign(h.row, change);
    await expect(
      createVerifiedGenerationInput(h.deps, h.admission)(
        h.destination,
        new AbortController().signal,
      ),
    ).rejects.toThrow('unavailable');
    expect(h.cache.pin).not.toHaveBeenCalled();
    expect(h.read).not.toHaveBeenCalled();
  }
});

it('does not trust stale positive ranges or emit data until the startup window revalidates', async () => {
  const h = fixture();
  h.state.bytes = Buffer.alloc(8);
  await expect(
    createVerifiedGenerationInput(h.deps, h.admission)(h.destination, new AbortController().signal),
  ).rejects.toBeInstanceOf(VerifiedStartBufferPending);
  expect(h.chunks).toEqual([]);
  expect(h.state.closed).toBe(true);
  expect(h.cache.unpin).toHaveBeenCalledTimes(1);
});

it('takes a private metadata snapshot and refuses output after an epoch change during read', async () => {
  const h = fixture();
  const mutable = { ...layout, pieceHashes: [...layout.pieceHashes] };
  const input = createVerifiedGenerationInput(h.deps, { ...h.admission, layout: mutable });
  mutable.pieceHashes.fill('0'.repeat(40));
  await input(h.destination, new AbortController().signal);
  expect(Buffer.concat(h.chunks)).toEqual(reference);
  const fenced = fixture();
  fenced.state.beforeRead = async () => {
    fenced.state.current = false;
  };
  await expect(
    createVerifiedGenerationInput(fenced.deps, fenced.admission)(
      fenced.destination,
      new AbortController().signal,
    ),
  ).rejects.toThrow('fenced');
  expect(fenced.chunks).toEqual([]);
  expect(fenced.cache.unpin).toHaveBeenCalledTimes(1);
});

it('retains the descriptor and pin while an aborted local read remains unsettled', async () => {
  const h = fixture();
  let release: () => void = () => undefined;
  let started: () => void = () => undefined;
  const reading = new Promise<void>((resolve) => {
    started = resolve;
  });
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  h.state.beforeRead = async () => {
    started();
    await gate;
  };
  const abort = new AbortController();
  const feeding = createVerifiedGenerationInput(h.deps, h.admission)(h.destination, abort.signal);
  const rejected = expect(feeding).rejects.toThrow();
  await reading;
  abort.abort();
  expect(h.cache.unpin).not.toHaveBeenCalled();
  expect(h.state.closed).toBe(false);
  release();
  await rejected;
  expect(h.state.closed).toBe(true);
  expect(h.cache.unpin).toHaveBeenCalledTimes(1);
  expect(h.chunks).toEqual([]);
});

it('bounds startup quantities and reports unconfirmed exact pin release', async () => {
  const h = fixture();
  for (const startBufferBytes of [0, -1, 9, 0.5, NaN])
    expect(() =>
      createVerifiedGenerationInput(h.deps, { ...h.admission, startBufferBytes }),
    ).toThrow(RangeError);
  h.cache.unpin.mockReturnValue(false);
  await expect(
    createVerifiedGenerationInput(h.deps, h.admission)(h.destination, new AbortController().signal),
  ).rejects.toThrow('release unconfirmed');
});

it('retains the independent playback lease after feeder EOF until explicit session release', async () => {
  const h = fixture();
  h.cache.pin.mockReturnValueOnce('session-pin').mockReturnValueOnce('descriptor-pin');
  const admission = { ...h.admission };
  const source = createVerifiedGenerationSource(h.deps, admission);
  admission.generationId = 'changed-after-admission';
  await source.feed(h.destination, new AbortController().signal);
  expect(h.cache.unpin.mock.calls).toEqual([[h.row.id, 'descriptor-pin']]);
  source.release();
  source.release();
  expect(h.cache.unpin.mock.calls).toEqual([
    [h.row.id, 'descriptor-pin'],
    [h.row.id, 'session-pin'],
  ]);
});

it('stops future destination writes when the cache epoch changes', async () => {
  const h = fixture();
  const destination = new Writable({
    write(chunk: Buffer, _encoding, done) {
      h.chunks.push(Buffer.from(chunk));
      h.state.current = false;
      done();
    },
  });
  await expect(
    createVerifiedGenerationInput(h.deps, h.admission)(destination, new AbortController().signal),
  ).rejects.toThrow();
  expect(Buffer.concat(h.chunks)).toEqual(reference.subarray(0, 4));
  expect(h.state.closed).toBe(true);
  expect(h.cache.unpin).toHaveBeenCalledTimes(1);
});
