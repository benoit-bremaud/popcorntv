import { createHash } from 'node:crypto';

const MAX_PIECE_BYTES = 4 * 1024 * 1024;
/** Bounds both layout metadata and completion hints before any file read. */
export const MAX_PREPARATION_PIECES = 65_536;

/** Selected file v1 layout; hashes are transport piece hashes in file order. */
export interface PreparationPieceLayout {
  readonly fileSize: number;
  readonly pieceSize: number;
  readonly tailPaddingBytes?: number;
  readonly pieceHashes: readonly string[];
}

/** Descriptor-bound local read boundary; opening and ownership checks belong to the caller. */
export interface PreparationPieceReader {
  read(
    buffer: Buffer,
    offset: number,
    length: number,
    position: number,
  ): Promise<{ bytesRead: number }>;
}

/** Half-open observed byte range, requiring revalidation before a later playback read. */
export interface VerifiedPreparationRange {
  start: number;
  end: number;
}

function normalizePieceHashes(layout: PreparationPieceLayout): string[] {
  const { fileSize, pieceSize, pieceHashes } = layout;
  if (
    !Number.isSafeInteger(fileSize) ||
    fileSize < 1 ||
    !Number.isSafeInteger(pieceSize) ||
    pieceSize < 1 ||
    pieceSize > MAX_PIECE_BYTES ||
    (layout.tailPaddingBytes !== undefined &&
      (layout.tailPaddingBytes <= 0 ||
        layout.tailPaddingBytes !== (pieceSize - (fileSize % pieceSize)) % pieceSize)) ||
    pieceHashes.length > MAX_PREPARATION_PIECES ||
    pieceHashes.length !== Math.ceil(fileSize / pieceSize)
  ) {
    throw new RangeError('Invalid preparation piece layout');
  }
  const hashes: string[] = [];
  for (const hash of pieceHashes) {
    if (typeof hash !== 'string' || hash.length !== 40 || !/^[\da-f]+$/i.test(hash)) {
      throw new RangeError('Invalid preparation piece hash');
    }
    hashes.push(hash.toLowerCase());
  }
  return hashes;
}

/** Freeze validated metadata once and return the exact private buffer which passed its digest. */
export function createVerifiedPreparationReader(layout: PreparationPieceLayout) {
  const hashes = normalizePieceHashes(layout);
  const { fileSize, pieceSize } = layout;
  const padding = layout.tailPaddingBytes ?? 0;
  return Object.freeze({
    fileSize,
    pieceSize,
    pieceCount: hashes.length,
    async read(
      file: PreparationPieceReader,
      index: number,
      signal?: AbortSignal,
    ): Promise<Buffer | undefined> {
      signal?.throwIfAborted();
      if (!Number.isSafeInteger(index) || index < 0 || index >= hashes.length)
        throw new RangeError('Invalid preparation piece index');
      const start = index * pieceSize;
      const bytes = Buffer.alloc(Math.min(pieceSize, fileSize - start));
      const { bytesRead } = await file.read(bytes, 0, bytes.length, start);
      signal?.throwIfAborted();
      if (bytesRead !== bytes.length) return undefined;
      const digest = createHash('sha1').update(bytes);
      if (padding && index === hashes.length - 1) digest.update(Buffer.alloc(padding));
      return digest.digest('hex') === hashes[index] ? bytes : undefined;
    },
  });
}

/** Binds a generation to the exact ordered single-file layout, independent of hash casing. */
export function fingerprintPreparationLayout(layout: PreparationPieceLayout): string {
  const hashes = normalizePieceHashes(layout);
  const identity: unknown[] = [layout.fileSize, layout.pieceSize, hashes];
  if (layout.tailPaddingBytes) identity.push(layout.tailPaddingBytes);
  return createHash('sha256').update(JSON.stringify(identity)).digest('hex');
}

/**
 * Rechecks completion hints against an admitted single-file v1 layout and an owned
 * descriptor. The half-open ranges describe observations for recovery, not proof
 * for a later playback read of a mutable file. Read failures and cancellation
 * propagate so callers cannot mistake partial results for completed reconciliation.
 */
export async function revalidatePreparationRanges(
  file: PreparationPieceReader,
  layout: PreparationPieceLayout,
  completedPieces: readonly number[],
  signal?: AbortSignal,
): Promise<VerifiedPreparationRange[]> {
  signal?.throwIfAborted();
  const reader = createVerifiedPreparationReader(layout);
  const { pieceSize } = reader;
  if (completedPieces.length > MAX_PREPARATION_PIECES) {
    throw new RangeError('Too many preparation piece hints');
  }
  const candidates = new Set<number>();
  for (const index of completedPieces) {
    if (!Number.isInteger(index) || index < 0 || index >= reader.pieceCount) {
      throw new RangeError('Invalid preparation piece hint');
    }
    candidates.add(index);
  }

  const ranges: VerifiedPreparationRange[] = [];
  for (const index of [...candidates].sort((a, b) => a - b)) {
    signal?.throwIfAborted();
    const start = index * pieceSize;
    const bytes = await reader.read(file, index, signal);
    if (bytes === undefined) continue;
    const end = start + bytes.length;
    const previous = ranges.at(-1);
    if (previous?.end === start) {
      previous.end = end;
    } else {
      ranges.push({ start, end });
    }
  }
  return ranges;
}
