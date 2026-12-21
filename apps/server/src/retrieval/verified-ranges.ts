import { createHash } from 'node:crypto';

const MAX_PIECE_BYTES = 4 * 1024 * 1024;
/** Bounds both layout metadata and completion hints before any file read. */
export const MAX_PREPARATION_PIECES = 65_536;

/** Admitted single-file v1 layout; hashes are transport piece hashes in file order. */
export interface PreparationPieceLayout {
  readonly fileSize: number;
  readonly pieceSize: number;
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

/** Binds a generation to the exact ordered single-file layout, independent of hash casing. */
export function fingerprintPreparationLayout(layout: PreparationPieceLayout): string {
  const hashes = normalizePieceHashes(layout);
  return createHash('sha256')
    .update(JSON.stringify([layout.fileSize, layout.pieceSize, hashes]))
    .digest('hex');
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
  const { fileSize, pieceSize } = layout;
  const hashes = normalizePieceHashes(layout);
  if (completedPieces.length > MAX_PREPARATION_PIECES) {
    throw new RangeError('Too many preparation piece hints');
  }
  const candidates = new Set<number>();
  for (const index of completedPieces) {
    if (!Number.isInteger(index) || index < 0 || index >= hashes.length) {
      throw new RangeError('Invalid preparation piece hint');
    }
    candidates.add(index);
  }

  const ranges: VerifiedPreparationRange[] = [];
  for (const index of [...candidates].sort((a, b) => a - b)) {
    signal?.throwIfAborted();
    const start = index * pieceSize;
    const end = Math.min(start + pieceSize, fileSize);
    const bytes = Buffer.alloc(end - start);
    // Sequential on purpose: one piece buffer in memory at a time.
    const { bytesRead } = await file.read(bytes, 0, bytes.length, start); // NOSONAR
    signal?.throwIfAborted();
    if (
      bytesRead !== bytes.length ||
      // BitTorrent v1 piece hashes are SHA-1 by protocol; an integrity check, not a security one.
      createHash('sha1').update(bytes).digest('hex') !== hashes[index] // NOSONAR
    ) {
      continue;
    }
    const previous = ranges.at(-1);
    if (previous?.end === start) {
      previous.end = end;
    } else {
      ranges.push({ start, end });
    }
  }
  return ranges;
}
