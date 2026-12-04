import { createHash } from 'node:crypto';
import { mkdtemp, open, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';
import {
  fingerprintPreparationLayout,
  revalidatePreparationRanges,
  MAX_PREPARATION_PIECES,
} from './verified-ranges.js';

const fixture = ['abcd', 'efgh', 'ijkl', 'mnop', 'qr'];
const layout = {
  fileSize: 18,
  pieceSize: 4,
  pieceHashes: fixture.map((piece) => createHash('sha1').update(piece).digest('hex').toUpperCase()),
};

let directory: string | undefined;

it('bounds observation work and rejects cancellation before any read', async () => {
  const read = vi.fn<Parameters<typeof revalidatePreparationRanges>[0]['read']>();
  await expect(
    revalidatePreparationRanges(
      { read },
      layout,
      Array<number>(MAX_PREPARATION_PIECES + 1).fill(0),
    ),
  ).rejects.toThrow('Too many preparation piece hints');
  const controller = new AbortController();
  controller.abort(new Error('stopped before verification'));
  await expect(
    revalidatePreparationRanges({ read }, layout, [0], controller.signal),
  ).rejects.toThrow('stopped before verification');
  expect(read).not.toHaveBeenCalled();
});

it('binds persisted coverage to the exact ordered layout, with case-insensitive hashes', () => {
  expect(fingerprintPreparationLayout(layout)).toBe(
    fingerprintPreparationLayout({
      ...layout,
      pieceHashes: layout.pieceHashes.map((hash) => hash.toLowerCase()),
    }),
  );
  expect(fingerprintPreparationLayout(layout)).not.toBe(
    fingerprintPreparationLayout({
      ...layout,
      pieceHashes: [...layout.pieceHashes].reverse(),
    }),
  );
});

it('validates every hint before reading even one piece and handles an empty observation', async () => {
  const read = vi.fn<Parameters<typeof revalidatePreparationRanges>[0]['read']>();
  await expect(revalidatePreparationRanges({ read }, layout, [])).resolves.toEqual([]);
  for (const hint of [-1, 0.1, NaN, Infinity, 5])
    await expect(revalidatePreparationRanges({ read }, layout, [0, hint])).rejects.toThrow(
      RangeError,
    );
  expect(read).not.toHaveBeenCalled();
});

afterEach(async () => {
  if (directory) await rm(directory, { recursive: true, force: true });
  directory = undefined;
});

async function openCache() {
  directory = await mkdtemp(join(tmpdir(), 'popcorntv-pieces-'));
  return open(join(directory, 'synthetic.bin'), 'wx+');
}

it('merges adjacent valid pieces, skips a sparse gap and accepts a complete final short piece', async () => {
  const file = await openCache();
  try {
    await file.write('abcdefgh', 0, 'utf8');
    await file.write('mnopqr', 12, 'utf8');

    await expect(revalidatePreparationRanges(file, layout, [4, 3, 2, 1, 0, 1])).resolves.toEqual([
      { start: 0, end: 8 },
      { start: 12, end: 18 },
    ]);
    await expect(revalidatePreparationRanges(file, layout, [1])).resolves.toEqual([
      { start: 4, end: 8 },
    ]);
  } finally {
    await file.close();
  }
});

it('discards previously valid coverage after the file is changed and truncated', async () => {
  const file = await openCache();
  try {
    await file.write(fixture.join(''), 0, 'utf8');
    const candidates = [0, 1, 2, 3, 4];
    await expect(revalidatePreparationRanges(file, layout, candidates)).resolves.toEqual([
      { start: 0, end: 18 },
    ]);

    await file.write('EFGH', 4, 'utf8');
    await file.truncate(17);

    await expect(revalidatePreparationRanges(file, layout, candidates)).resolves.toEqual([
      { start: 0, end: 4 },
      { start: 8, end: 16 },
    ]);
  } finally {
    await file.close();
  }
});

it('rejects invalid layouts and out-of-range hints before reading bytes', async () => {
  const read = vi.fn<Parameters<typeof revalidatePreparationRanges>[0]['read']>();
  const file = { read };
  await expect(
    revalidatePreparationRanges(file, { ...layout, pieceSize: 4_194_305 }, [0]),
  ).rejects.toThrow('Invalid preparation piece layout');
  await expect(revalidatePreparationRanges(file, { ...layout, fileSize: 21 }, [0])).rejects.toThrow(
    'Invalid preparation piece layout',
  );
  await expect(
    revalidatePreparationRanges(
      file,
      { ...layout, pieceHashes: ['?', ...layout.pieceHashes.slice(1)] },
      [0],
    ),
  ).rejects.toThrow('Invalid preparation piece hash');
  await expect(revalidatePreparationRanges(file, layout, [0, 5])).rejects.toThrow(
    'Invalid preparation piece hint',
  );
  expect(read).not.toHaveBeenCalled();
});

it('propagates a read failure instead of returning the previously verified range', async () => {
  const read = vi.fn<Parameters<typeof revalidatePreparationRanges>[0]['read']>();
  read.mockImplementationOnce(async (buffer) => {
    Buffer.from('abcd').copy(buffer);
    return { bytesRead: 4 };
  });
  read.mockRejectedValueOnce(new Error('cache unavailable'));

  await expect(revalidatePreparationRanges({ read }, layout, [0, 1])).rejects.toThrow(
    'cache unavailable',
  );
  expect(read).toHaveBeenCalledTimes(2);
});

it('discards observations if cancelled while reading', async () => {
  const controller = new AbortController();
  const cancelled = new Error('verification stopped');
  const read = vi.fn<Parameters<typeof revalidatePreparationRanges>[0]['read']>();
  read.mockImplementationOnce(async () => {
    controller.abort(cancelled);
    return { bytesRead: 0 };
  });

  await expect(
    revalidatePreparationRanges({ read }, layout, [0, 1], controller.signal),
  ).rejects.toBe(cancelled);
  expect(read).toHaveBeenCalledTimes(1);
});
