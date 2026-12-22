import { createHash } from 'node:crypto';
import { hasControlChar } from '../library/path-guard.js';
import { fingerprintPreparationLayout, MAX_PREPARATION_PIECES } from './verified-ranges.js';
import type { PreparationPieceLayout } from './verified-ranges.js';

export const MAX_TORRENT_METAINFO_BYTES = 2 * 1024 * 1024;
const MAX_TRACKERS = 32;
const MAX_NODES = 4096;
const MAX_DEPTH = 16;
const INFO_KEYS = new Set(['length', 'name', 'piece length', 'pieces', 'private', 'source']);
type Value = number | Buffer | Value[] | Map<string, Value>;
type Refusal = 'malformed' | 'unsupported' | 'mismatch' | 'no_allowed_tracker';

/** Private submission artifact; every copy is independent of retained admitted bytes. */
export interface AdmittedTorrentMetainfo {
  readonly reference: string;
  readonly sourceName: string;
  readonly layout: PreparationPieceLayout;
  readonly layoutFingerprint: string;
  readonly trackerCount: number;
  copyMetainfo(): Uint8Array;
}

export type TorrentMetainfoAdmission =
  | { readonly state: 'admitted'; readonly artifact: AdmittedTorrentMetainfo }
  | { readonly state: 'refused'; readonly reason: Refusal };

class Rejected extends Error {
  constructor(readonly reason: Refusal) {
    super('Torrent metainfo refused');
  }
}

/** Short printable ASCII, strictly after the previous key of the same dictionary. */
function canonicalKey(key: Buffer, previous: Buffer | undefined): boolean {
  return (
    key.length > 0 &&
    key.length <= 64 &&
    key.every((byte) => byte >= 32 && byte <= 126) &&
    (!previous || Buffer.compare(previous, key) < 0)
  );
}

/** Deliberately limited v1 decoder: unknown dictionaries still obey the same work budget. */
class Decoder {
  private offset = 0;
  private nodes = 0;
  infoSpan: readonly [number, number] | undefined;

  constructor(private readonly bytes: Buffer) {}

  decode(): Map<string, Value> {
    const root = this.value(0);
    if (!(root instanceof Map) || this.offset !== this.bytes.length)
      throw new Rejected('malformed');
    return root;
  }

  private value(depth: number): Value {
    if (depth > MAX_DEPTH || ++this.nodes > MAX_NODES) throw new Rejected('malformed');
    const token = this.bytes[this.offset];
    if (token !== undefined && token >= 48 && token <= 57) return this.string();
    if (token === 105) return this.integer();
    if (token === 108) return this.list(depth);
    if (token === 100) return this.dictionary(depth);
    throw new Rejected('malformed');
  }

  private integer(): number {
    this.offset += 1;
    const start = this.offset;
    while (this.bytes[this.offset] !== 101) {
      if (this.offset >= this.bytes.length || this.offset - start >= 17)
        throw new Rejected('malformed');
      this.offset += 1;
    }
    const encoded = this.bytes.toString('latin1', start, this.offset++);
    if (!/^(0|[1-9]\d*|-[1-9]\d*)$/.test(encoded)) throw new Rejected('malformed');
    const integer = Number(encoded);
    if (!Number.isSafeInteger(integer)) throw new Rejected('malformed');
    return integer;
  }

  private list(depth: number): Value[] {
    this.offset += 1;
    const values: Value[] = [];
    while (this.bytes[this.offset] !== 101) {
      if (this.offset >= this.bytes.length) throw new Rejected('malformed');
      values.push(this.value(depth + 1));
    }
    this.offset += 1;
    return values;
  }

  private dictionary(depth: number): Map<string, Value> {
    this.offset += 1;
    const entries = new Map<string, Value>();
    let previous: Buffer | undefined;
    while (this.bytes[this.offset] !== 101) {
      if (this.offset >= this.bytes.length) throw new Rejected('malformed');
      const key = this.string();
      if (!canonicalKey(key, previous)) throw new Rejected('malformed');
      previous = key;
      const name = key.toString('ascii');
      const start = this.offset;
      entries.set(name, this.value(depth + 1));
      if (depth === 0 && name === 'info') this.infoSpan = [start, this.offset];
    }
    this.offset += 1;
    return entries;
  }

  private string(): Buffer {
    const start = this.offset;
    while (this.bytes[this.offset] !== 58) {
      const byte = this.bytes[this.offset];
      if (byte === undefined || byte < 48 || byte > 57 || this.offset - start >= 7)
        throw new Rejected('malformed');
      this.offset += 1;
    }
    const encoded = this.bytes.toString('ascii', start, this.offset++);
    if (!/^(0|[1-9]\d*)$/.test(encoded)) throw new Rejected('malformed');
    const end = this.offset + Number(encoded);
    if (end > this.bytes.length) throw new Rejected('malformed');
    const value = this.bytes.subarray(this.offset, end);
    this.offset = end;
    return value;
  }
}

function text(value: Value | undefined, limit: number): string {
  if (!Buffer.isBuffer(value) || value.length < 1 || value.length > limit)
    throw new Rejected('unsupported');
  const decoded = value.toString('utf8');
  if (!Buffer.from(decoded, 'utf8').equals(value) || hasControlChar(decoded))
    throw new Rejected('unsupported');
  return decoded;
}

export function validateTracker(value: string): void {
  // Exact configured spellings are retained. The transport still owns DNS/route policy.
  if (value.length < 1 || value.length > 2048 || hasControlChar(value))
    throw new RangeError('Invalid tracker allowlist');
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    /* log: n/a — invalid static policy is a configuration error. */ throw new RangeError(
      'Invalid tracker allowlist',
    );
  }
  if (
    !['https:', 'http:', 'udp:'].includes(url.protocol) ||
    !url.hostname ||
    url.username ||
    url.password ||
    url.hash
  )
    throw new RangeError('Invalid tracker allowlist');
}

function trackers(root: Map<string, Value>, allowed: ReadonlySet<string>): string[] {
  const found: string[] = [];
  const take = (raw: Value | undefined) => {
    const url = text(raw, 2048);
    if (allowed.has(url) && !found.includes(url)) found.push(url);
    if (found.length > MAX_TRACKERS) throw new Rejected('unsupported');
  };
  if (root.has('announce')) take(root.get('announce'));
  const tiers = root.get('announce-list');
  if (tiers !== undefined) {
    if (!Array.isArray(tiers) || tiers.length > MAX_TRACKERS) throw new Rejected('unsupported');
    for (const tier of tiers) {
      if (!Array.isArray(tier) || tier.length < 1 || tier.length > MAX_TRACKERS)
        throw new Rejected('unsupported');
      for (const url of tier) take(url);
    }
  }
  if (!found.length) throw new Rejected('no_allowed_tracker');
  return found;
}

function encodedString(value: string): Buffer {
  const bytes = Buffer.from(value, 'utf8');
  return Buffer.concat([Buffer.from(`${bytes.length}:`, 'ascii'), bytes]);
}

/** BitTorrent v1 mandates SHA-1 for the info-hash: a protocol identity, not a security proof. */
function infoHashOf(rawInfo: Buffer): string {
  return createHash('sha1').update(rawInfo).digest('hex'); // NOSONAR
}

interface ExpectedTorrent {
  readonly reference: string;
  readonly expectedBytes: number;
}

interface PinnedArchive {
  readonly infoHash: string;
  readonly identifier: string;
  readonly filename: string;
  readonly payloadBytes: number;
}

type AdmittedLayout = Pick<AdmittedTorrentMetainfo, 'sourceName' | 'layout' | 'layoutFingerprint'>;

function validateAdmissionPolicy(
  expected: ExpectedTorrent,
  allowedTrackers: readonly string[],
): void {
  if (
    !/^[\da-f]{40}$/.test(expected.reference) ||
    !Number.isSafeInteger(expected.expectedBytes) ||
    expected.expectedBytes < 1 ||
    allowedTrackers.length > MAX_TRACKERS
  )
    throw new RangeError('Invalid metainfo admission policy');
  for (const url of allowedTrackers) validateTracker(url);
}

function admitPinnedArchive(
  bytes: Buffer,
  expected: ExpectedTorrent,
  archive: PinnedArchive,
): AdmittedLayout {
  if (archive.payloadBytes !== expected.expectedBytes) throw new Rejected('mismatch');
  const selected = selectArchiveMovie(bytes, {
    reference: expected.reference,
    expectedBytes: expected.expectedBytes,
    identifier: archive.identifier,
    filename: archive.filename,
  });
  if (!selected) throw new Rejected('unsupported');
  return {
    sourceName: archive.filename,
    layout: selected.layout,
    layoutFingerprint: selected.layoutFingerprint,
  };
}

/** Refuses unknown info fields and returns the safe single-file name. */
function singleFileName(info: Map<string, Value>): string {
  if ([...info.keys()].some((key) => !INFO_KEYS.has(key))) throw new Rejected('unsupported');
  if (info.has('private') && info.get('private') !== 0 && info.get('private') !== 1)
    throw new Rejected('unsupported');
  if (info.has('source')) text(info.get('source'), 256);
  const name = text(info.get('name'), 255);
  if (name === '.' || name === '..' || /[\\/:]/.test(name)) throw new Rejected('unsupported');
  return name;
}

function admitSingleFile(
  info: Map<string, Value>,
  reference: string,
  expected: ExpectedTorrent,
): AdmittedLayout {
  const sourceName = singleFileName(info);
  if (reference !== expected.reference || info.get('length') !== expected.expectedBytes)
    throw new Rejected('mismatch');
  const pieceSize = info.get('piece length');
  const pieces = info.get('pieces');
  if (
    typeof pieceSize !== 'number' ||
    !Buffer.isBuffer(pieces) ||
    pieces.length === 0 ||
    pieces.length % 20 !== 0 ||
    pieces.length / 20 > MAX_PREPARATION_PIECES
  )
    throw new Rejected('unsupported');
  const pieceHashes: string[] = [];
  for (let offset = 0; offset < pieces.length; offset += 20)
    pieceHashes.push(pieces.toString('hex', offset, offset + 20));
  const layout = Object.freeze({
    fileSize: expected.expectedBytes,
    pieceSize,
    pieceHashes: Object.freeze(pieceHashes),
  });
  try {
    return { sourceName, layout, layoutFingerprint: fingerprintPreparationLayout(layout) };
  } catch {
    /* log: n/a — unsupported untrusted piece geometry is refused. */ throw new Rejected(
      'unsupported',
    );
  }
}

/** Keep tier order as one fallback tier, without forwarding unapproved endpoints or extensions. */
function outboundEnvelope(approved: readonly string[], rawInfo: Buffer): Buffer {
  const encodedTrackers = approved.map(encodedString);
  const primary = encodedTrackers[0];
  if (!primary) throw new Rejected('no_allowed_tracker');
  return Buffer.concat([
    Buffer.from('d8:announce'),
    primary,
    Buffer.from('13:announce-listll'),
    ...encodedTrackers,
    Buffer.from('ee4:info'),
    rawInfo,
    Buffer.from('e'),
  ]);
}

/**
 * Admit single-file v1 metadata or one explicitly pinned aligned archive MP4 and rebuild only its outer network envelope.
 * No provider URL is fetched, no destination path selected and no job is registered.
 * SHA-1 is the protocol identity, never an authenticity or playable-media proof.
 */
export function admitTorrentMetainfo(
  input: Uint8Array,
  expected: ExpectedTorrent,
  allowedTrackers: readonly string[],
  archive?: PinnedArchive,
): TorrentMetainfoAdmission {
  validateAdmissionPolicy(expected, allowedTrackers);
  if (
    !(input.buffer instanceof ArrayBuffer) ||
    input.byteLength < 1 ||
    input.byteLength > MAX_TORRENT_METAINFO_BYTES
  )
    return { state: 'refused', reason: 'malformed' };
  const bytes = Buffer.from(input);
  try {
    const decoder = new Decoder(bytes);
    const root = decoder.decode();
    const info = root.get('info');
    if (!(info instanceof Map) || !decoder.infoSpan) throw new Rejected('malformed');
    const rawInfo = bytes.subarray(...decoder.infoSpan);
    const reference = infoHashOf(rawInfo);
    const admitted =
      archive?.infoHash === expected.reference
        ? admitPinnedArchive(bytes, expected, archive)
        : admitSingleFile(info, reference, expected);
    const approved = trackers(root, new Set(allowedTrackers));
    const outbound = outboundEnvelope(approved, rawInfo);
    return {
      state: 'admitted',
      artifact: Object.freeze({
        reference,
        sourceName: admitted.sourceName,
        layout: admitted.layout,
        layoutFingerprint: admitted.layoutFingerprint,
        trackerCount: approved.length,
        copyMetainfo: () => new Uint8Array(outbound),
      }),
    };
  } catch (error) {
    if (error instanceof Rejected) return { state: 'refused', reason: error.reason };
    throw error;
  }
}

/** Inspection only. Torrent offsets include padding entries, unlike some client file lists. */
export interface ArchiveMovieSelection {
  readonly torrentBytes: number;
  readonly offset: number;
  readonly firstPiece: number;
  readonly layout: PreparationPieceLayout;
  readonly layoutFingerprint: string;
}

const archiveKeys = new Set(['collections', 'files', 'name', 'piece length', 'pieces']);
const fileKeys = new Set(['attr', 'crc32', 'length', 'md5', 'mtime', 'path', 'sha1']);

function archiveEntry(value: Value) {
  if (!(value instanceof Map) || [...value.keys()].some((key) => !fileKeys.has(key)))
    throw new Rejected('unsupported');
  const size = value.get('length');
  const path = value.get('path');
  if (typeof size !== 'number' || size < 1 || !Array.isArray(path))
    throw new Rejected('unsupported');
  const name = text(path[0], 255);
  if (value.has('attr')) {
    if (
      text(value.get('attr'), 1) !== 'p' ||
      path.length !== 2 ||
      name !== '.____padding_file' ||
      !/^\d+$/.test(text(path[1], 20))
    )
      throw new Rejected('unsupported');
    return { size, name: name + '/' + text(path[1], 20), padding: true };
  }
  if (
    path.length !== 1 ||
    name === '.' ||
    name === '..' ||
    name === '.____padding_file' ||
    /[\\/:]/.test(name)
  )
    throw new Rejected('unsupported');
  return { size, name, padding: false };
}

interface ExpectedArchiveMovie extends ExpectedTorrent {
  readonly identifier: string;
  readonly filename: string;
}

/** The info dictionary of exactly the expected archive item. */
function archiveInfo(
  bytes: Buffer,
  expected: ExpectedArchiveMovie,
): Map<string, Value> | undefined {
  const decoder = new Decoder(bytes);
  const info = decoder.decode().get('info');
  if (
    !(info instanceof Map) ||
    !decoder.infoSpan ||
    [...info.keys()].some((key) => !archiveKeys.has(key)) ||
    text(info.get('name'), 255) !== expected.identifier ||
    infoHashOf(bytes.subarray(...decoder.infoSpan)) !== expected.reference
  )
    return undefined;
  return info;
}

type ArchiveEntry = ReturnType<typeof archiveEntry>;

/** Padding completing the movie's last piece, 0 when none is needed, undefined when shared. */
function tailPadding(
  movie: ArchiveEntry,
  next: ArchiveEntry | undefined,
  pieceSize: number,
): number | undefined {
  const remainder = movie.size % pieceSize;
  if (!remainder || !next) return 0;
  const padding = pieceSize - remainder;
  return next.padding && next.size === padding ? padding : undefined;
}

/** Piece-aligned position of the expected movie among uniquely named entries. */
function locateMovie(
  entries: readonly ArchiveEntry[],
  pieceSize: number,
  expected: ExpectedArchiveMovie,
): { offset: number; torrentBytes: number; padding: number } | undefined {
  if (new Set(entries.map((entry) => entry.name)).size !== entries.length) return undefined;
  let offset = -1;
  let torrentBytes = 0;
  let padding: number | undefined = 0;
  for (const [index, entry] of entries.entries()) {
    if (entry.name === expected.filename) {
      if (entry.size !== expected.expectedBytes || torrentBytes % pieceSize !== 0) return undefined;
      offset = torrentBytes;
      padding = tailPadding(entry, entries[index + 1], pieceSize);
    }
    torrentBytes += entry.size;
    if (!Number.isSafeInteger(torrentBytes)) return undefined;
  }
  return offset < 0 || padding === undefined ? undefined : { offset, torrentBytes, padding };
}

/** Select one exact MP4, refusing pieces shared with any other real file. */
export function selectArchiveMovie(
  input: Uint8Array,
  expected: ExpectedArchiveMovie,
): ArchiveMovieSelection | undefined {
  if (
    !(input.buffer instanceof ArrayBuffer) ||
    !input.length ||
    input.length > MAX_TORRENT_METAINFO_BYTES ||
    !expected.filename.endsWith('.mp4') ||
    !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(expected.identifier)
  )
    return undefined;
  try {
    const info = archiveInfo(Buffer.from(input), expected);
    if (!info) return undefined;
    const files = info.get('files');
    const pieceSize = info.get('piece length');
    const pieces = info.get('pieces');
    if (
      !Array.isArray(files) ||
      typeof pieceSize !== 'number' ||
      pieceSize < 1 ||
      !Buffer.isBuffer(pieces) ||
      pieces.length > 20 * MAX_PREPARATION_PIECES
    )
      return undefined;
    const located = locateMovie(files.map(archiveEntry), pieceSize, expected);
    if (!located) return undefined;
    const { offset, torrentBytes, padding } = located;
    if (pieces.length !== 20 * Math.ceil(torrentBytes / pieceSize)) return undefined;
    const firstPiece = offset / pieceSize;
    const pieceHashes = Array.from(
      { length: Math.ceil(expected.expectedBytes / pieceSize) },
      (_, i) => pieces.toString('hex', (firstPiece + i) * 20, (firstPiece + i + 1) * 20),
    );
    const layout = Object.freeze({
      fileSize: expected.expectedBytes,
      pieceSize,
      pieceHashes: Object.freeze(pieceHashes),
      ...(padding ? { tailPaddingBytes: padding } : {}),
    });
    return Object.freeze({
      torrentBytes,
      offset,
      firstPiece,
      layout,
      layoutFingerprint: fingerprintPreparationLayout(layout),
    });
  } catch (error) {
    if (error instanceof Rejected || error instanceof RangeError) return undefined;
    throw error;
  }
}
