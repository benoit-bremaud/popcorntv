import { randomUUID } from 'node:crypto';
import { basename, isAbsolute, resolve } from 'node:path';
import { z } from 'zod';
import {
  exchangeNativeFrame,
  openNativeResponse,
  sealNativeRequest,
  verifyNativeSocket,
} from './native-socket.js';

const VERSION = 7;
const MAX_REQUEST = 16 * 1024;
const MAX_RESPONSE = 4 * 1024 * 1024;
const MAX_METAINFO = 2 * 1024 * 1024;
const INT32 = 2_147_483_647;
const LOCATOR = /^[a-f0-9]{32}$/;

const id = z.int().min(1).max(INT32);
const indexersSchema = z.strictObject({
  indexers: z
    .array(z.strictObject({ id, enable: z.boolean(), protocol: z.enum(['torrent', 'other']) }))
    .max(1000),
  statuses: z
    .array(
      z.strictObject({
        indexerId: id,
        disabledTill: z.iso.datetime({ offset: true }).nullable(),
      }),
    )
    .max(1000),
});
const releaseSchema = z.strictObject({
  indexerId: id,
  protocol: z.enum(['torrent', 'other']),
  guid: z.string().min(1).max(4096),
  infoHash: z
    .string()
    .regex(/^[0-9A-Fa-f]{40}$/)
    .nullable(),
  infoUrl: z.string().max(2048).nullable(),
  size: z.int().min(1).max(Number.MAX_SAFE_INTEGER),
  seeders: z.int().min(0).max(INT32),
  imdbId: z.int().min(0).max(9_999_999_999),
  tmdbId: z.int().min(0).max(INT32),
  categories: z.array(z.strictObject({ id: z.int().min(0).max(INT32) })).max(100),
  locator: z.string().regex(LOCATOR).optional(),
});
const releasesSchema = z.strictObject({ releases: z.array(releaseSchema).max(100) });
const metainfoSchema = z.strictObject({
  data: z
    .string()
    .max(Math.ceil(MAX_METAINFO / 3) * 4)
    .regex(/^[A-Za-z0-9+/]+={0,2}$/),
});

export type ProwlarrIndexers = z.infer<typeof indexersSchema>;
export type RelayedRelease = z.infer<typeof releaseSchema>;

/** Search and torrent-body reads relayed by the native engine (ADR-0049); the key never lives here.
 * `undefined` is the engine's categorical "unavailable"; a transport or shape failure throws.
 */
export interface NativeSearchTransport {
  readonly listIndexers: (signal: AbortSignal) => Promise<ProwlarrIndexers | undefined>;
  readonly search: (
    query: { readonly indexerId: number; readonly tmdbId: number; readonly query: string },
    signal: AbortSignal,
  ) => Promise<readonly RelayedRelease[] | undefined>;
  readonly readMetainfo: (
    locator: string,
    signal: AbortSignal,
  ) => Promise<Uint8Array | 'locator_unknown' | undefined>;
}

export interface NativeSearchTransportOptions {
  /** `search.sock`, beside `control.sock` in the same private directory. */
  readonly socketPath: string;
  readonly credential: {
    readonly name: string;
    readonly key: Uint8Array;
    readonly expiresAtMs: number;
  };
  readonly now?: () => number;
  readonly timeoutMs?: number;
}

/** True when the value is a locator id the engine could have issued; content stays opaque. */
export function isSearchLocator(value: unknown): value is string {
  return typeof value === 'string' && LOCATOR.test(value);
}

/** One request at a time on its own socket, so search never occupies the control slot. */
export function createNativeSearchTransport(
  options: NativeSearchTransportOptions,
): NativeSearchTransport {
  const path = options.socketPath;
  const key = Buffer.from(options.credential.key);
  const { name, expiresAtMs } = options.credential;
  const now = options.now ?? Date.now;
  const timeoutMs = options.timeoutMs ?? 30_000;
  let active = false;

  function credential(): void {
    const stamp = now();
    if (
      !/^[a-z][a-z0-9-]{0,63}$/.test(name) ||
      key.length !== 32 ||
      !Number.isSafeInteger(stamp) ||
      stamp < 0 ||
      !Number.isSafeInteger(expiresAtMs) ||
      expiresAtMs <= stamp ||
      expiresAtMs > stamp + 90 * 86_400_000
    )
      throw new Error('Private native credential unavailable');
  }
  credential();
  if (
    !isAbsolute(path) ||
    path !== resolve(path) ||
    basename(path) !== 'search.sock' ||
    Buffer.byteLength(path) > 103 ||
    path.includes('\0') ||
    !Number.isSafeInteger(timeoutMs) ||
    timeoutMs < 1 ||
    timeoutMs > 45_000
  )
    throw new RangeError('Invalid private native search configuration');

  /** Answer body without the envelope; `undefined` for `unavailable`. */
  async function request(
    operation: 'list_indexers' | 'search' | 'read_metainfo',
    argumentsValue: Record<string, unknown>,
    expected: string,
    signal: AbortSignal,
  ): Promise<Record<string, unknown> | 'locator_unknown' | undefined> {
    if (active) throw new Error('Private native search busy');
    active = true;
    try {
      credential();
      signal.throwIfAborted();
      await verifyNativeSocket(path);
      signal.throwIfAborted();
      const stamp = now();
      const requestId = randomUUID();
      const body = Buffer.from(
        canonicalJson({
          ...argumentsValue,
          issuedAtMs: stamp,
          operation,
          requestId,
          validUntilMs: stamp + 5000,
          version: VERSION,
        }),
        'utf8',
      );
      if (body.length > MAX_REQUEST) throw new Error('Private native request budget');
      const response = await exchangeNativeFrame({
        path,
        frame: sealNativeRequest(key, body),
        signal,
        timeoutMs,
        maxResponse: MAX_RESPONSE,
      });
      credential();
      signal.throwIfAborted();
      const reply = openNativeResponse(key, requestId, response);
      if (
        reply === null ||
        typeof reply !== 'object' ||
        Array.isArray(reply) ||
        !('requestId' in reply) ||
        reply.requestId !== requestId ||
        !('version' in reply) ||
        reply.version !== VERSION ||
        !('kind' in reply)
      )
        throw new Error('Private native response invalid');
      const { kind } = reply;
      const rest = Object.fromEntries(
        Object.entries(reply).filter(
          ([field]) => !['kind', 'requestId', 'version'].includes(field),
        ),
      );
      if ((kind === 'unavailable' || kind === 'locator_unknown') && Object.keys(rest).length === 0)
        return kind === 'unavailable' ? undefined : 'locator_unknown';
      if (kind !== expected) throw new Error('Private native response invalid');
      return rest;
    } finally {
      active = false;
    }
  }

  return {
    async listIndexers(signal) {
      const rest = await request('list_indexers', {}, 'indexers', signal);
      if (rest === 'locator_unknown') throw new Error('Private native response invalid');
      return rest === undefined ? undefined : indexersSchema.parse(rest);
    },
    async search({ indexerId, tmdbId, query }, signal) {
      const text = query.trim();
      if (!id.safeParse(indexerId).success || !id.safeParse(tmdbId).success || !text)
        throw new RangeError('Invalid private native search');
      const rest = await request(
        'search',
        {
          categories: [2000],
          indexerId,
          kind: 'movie',
          query: Array.from(text).slice(0, 200).join('').trim(),
          tmdbId,
        },
        'releases',
        signal,
      );
      if (rest === 'locator_unknown') throw new Error('Private native response invalid');
      if (rest === undefined) return undefined;
      const { releases } = releasesSchema.parse(rest);
      if (releases.some((release) => release.indexerId !== indexerId))
        throw new Error('Private native response invalid');
      return releases;
    },
    async readMetainfo(locator, signal) {
      if (!isSearchLocator(locator)) throw new RangeError('Invalid private native locator');
      const rest = await request('read_metainfo', { locator }, 'metainfo', signal);
      if (rest === undefined || rest === 'locator_unknown') return rest;
      const data = Buffer.from(metainfoSchema.parse(rest).data, 'base64');
      if (data.length < 1 || data.length > MAX_METAINFO)
        throw new Error('Private native response invalid');
      return new Uint8Array(data);
    },
  };
}

/** Python's key order for the BMP field names of this protocol; never locale-dependent. */
function byCodeUnit(a: string, b: string): number {
  return a < b ? -1 : 1;
}

/** Python's `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`. */
export function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(',')}]`;
  if (value !== null && typeof value === 'object')
    return `{${Object.keys(value)
      .sort(byCodeUnit)
      .map(
        (field) =>
          `${JSON.stringify(field)}:${canonicalJson((value as Record<string, unknown>)[field])}`,
      )
      .join(',')}}`;
  return JSON.stringify(value);
}
