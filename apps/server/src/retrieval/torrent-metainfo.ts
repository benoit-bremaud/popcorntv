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
    if (token === 105) {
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
    if (token === 108 || token === 100) {
      this.offset += 1;
      const values: Value[] = [];
      const entries = new Map<string, Value>();
      let previous: Buffer | undefined;
      while (this.bytes[this.offset] !== 101) {
        if (this.offset >= this.bytes.length) throw new Rejected('malformed');
        if (token === 108) values.push(this.value(depth + 1));
        else {
          const key = this.string();
          if (
            key.length === 0 ||
            key.length > 64 ||
            key.some((byte) => byte < 32 || byte > 126) ||
            (previous && Buffer.compare(previous, key) >= 0)
          )
            throw new Rejected('malformed');
          previous = key;
          const name = key.toString('ascii');
          const start = this.offset;
          entries.set(name, this.value(depth + 1));
          if (depth === 0 && name === 'info') this.infoSpan = [start, this.offset];
        }
      }
      this.offset += 1;
      return token === 108 ? values : entries;
    }
    throw new Rejected('malformed');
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

/**
 * Admit single-file v1 metadata or one explicitly pinned aligned archive MP4 and rebuild only its outer network envelope.
 * No provider URL is fetched, no destination path selected and no job is registered.
 * SHA-1 is the protocol identity, never an authenticity or playable-media proof.
 */
export function admitTorrentMetainfo(
  input: Uint8Array,
  expected: { readonly reference: string; readonly expectedBytes: number },
  allowedTrackers: readonly string[],
  archive?: {
    readonly infoHash: string;
    readonly identifier: string;
    readonly filename: string;
    readonly payloadBytes: number;
  },
): TorrentMetainfoAdmission {
  if (
    !/^[\da-f]{40}$/.test(expected.reference) ||
    !Number.isSafeInteger(expected.expectedBytes) ||
    expected.expectedBytes < 1 ||
    allowedTrackers.length > MAX_TRACKERS
  )
    throw new RangeError('Invalid metainfo admission policy');
  for (const url of allowedTrackers) validateTracker(url);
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
    const reference = createHash('sha1').update(rawInfo).digest('hex');
    let sourceName: string;
    let layout: PreparationPieceLayout;
    let layoutFingerprint: string;
    if (archive && archive.infoHash === expected.reference) {
      if (archive.payloadBytes !== expected.expectedBytes) throw new Rejected('mismatch');
      const selected = selectArchiveMovie(bytes, {
        reference: expected.reference,
        expectedBytes: expected.expectedBytes,
        identifier: archive.identifier,
        filename: archive.filename,
      });
      if (!selected) throw new Rejected('unsupported');
      sourceName = archive.filename;
      layout = selected.layout;
      layoutFingerprint = selected.layoutFingerprint;
    } else {
      if ([...info.keys()].some((key) => !INFO_KEYS.has(key))) throw new Rejected('unsupported');
      if (info.has('private') && info.get('private') !== 0 && info.get('private') !== 1)
        throw new Rejected('unsupported');
      if (info.has('source')) text(info.get('source'), 256);
      sourceName = text(info.get('name'), 255);
      if (sourceName === '.' || sourceName === '..' || /[\\/:]/.test(sourceName))
        throw new Rejected('unsupported');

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
      layout = Object.freeze({
        fileSize: expected.expectedBytes,
        pieceSize,
        pieceHashes: Object.freeze(pieceHashes),
      });

      try {
        layoutFingerprint = fingerprintPreparationLayout(layout);
      } catch {
        /* log: n/a — unsupported untrusted piece geometry is refused. */ throw new Rejected(
          'unsupported',
        );
      }
    }
    const approved = trackers(root, new Set(allowedTrackers));
    // Keep tier order as one fallback tier, without forwarding unapproved endpoints or extensions.
    const encodedTrackers = approved.map(encodedString);
    const primary = encodedTrackers[0];
    if (!primary) throw new Rejected('no_allowed_tracker');
    const outbound = Buffer.concat([
      Buffer.from('d8:announce'),
      primary,
      Buffer.from('13:announce-listll'),
      ...encodedTrackers,
      Buffer.from('ee4:info'),
      rawInfo,
      Buffer.from('e'),
    ]);
    return {
      state: 'admitted',
      artifact: Object.freeze({
        reference,
        sourceName,
        layout,
        layoutFingerprint,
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

/** Select one exact MP4, refusing pieces shared with any other real file. */
export function selectArchiveMovie(
  input: Uint8Array,
  expected: { reference: string; identifier: string; filename: string; expectedBytes: number },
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
    const bytes = Buffer.from(input);
    const decoder = new Decoder(bytes);
    const info = decoder.decode().get('info');
    if (
      !(info instanceof Map) ||
      !decoder.infoSpan ||
      [...info.keys()].some((key) => !archiveKeys.has(key)) ||
      text(info.get('name'), 255) !== expected.identifier ||
      createHash('sha1')
        .update(bytes.subarray(...decoder.infoSpan))
        .digest('hex') !== expected.reference
    )
      return undefined;
    const files = info.get('files'),
      pieceSize = info.get('piece length'),
      pieces = info.get('pieces');
    if (
      !Array.isArray(files) ||
      typeof pieceSize !== 'number' ||
      pieceSize < 1 ||
      !Buffer.isBuffer(pieces) ||
      pieces.length > 20 * MAX_PREPARATION_PIECES
    )
      return undefined;
    const entries = files.map(archiveEntry);
    const names = new Set<string>();
    let offset = -1,
      torrentBytes = 0,
      padding = 0;
    for (const [index, entry] of entries.entries()) {
      if (names.has(entry.name)) return undefined;
      names.add(entry.name);
      if (entry.name === expected.filename) {
        if (entry.size !== expected.expectedBytes || torrentBytes % pieceSize !== 0)
          return undefined;
        offset = torrentBytes;
        const next = entries[index + 1];
        if (entry.size % pieceSize && next) {
          padding = pieceSize - (entry.size % pieceSize);
          if (!next.padding || next.size !== padding) return undefined;
        }
      }
      torrentBytes += entry.size;
      if (!Number.isSafeInteger(torrentBytes)) return undefined;
    }
    if (offset < 0 || pieces.length !== 20 * Math.ceil(torrentBytes / pieceSize)) return undefined;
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
