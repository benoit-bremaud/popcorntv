import { constants } from 'node:fs';
import { open, lstat } from 'node:fs/promises';
import { dirname, isAbsolute, join, normalize } from 'node:path';
import { z } from 'zod';
import {
  createNativeSearchTransport,
  type NativeSearchTransport,
} from './native-search-transport.js';
import { validateTracker } from './torrent-metainfo.js';

const positive = z.int().positive();
const rate = positive.max(2147483647);
const id = z.string().regex(/^[A-Za-z0-9_-]{1,128}$/);
const path = z
  .string()
  .max(4096)
  .refine(
    (value) =>
      isAbsolute(value) &&
      normalize(value) === value &&
      !value.endsWith('/') &&
      !value.includes('\0'),
  );
const numeric = z.string().regex(/^[1-9]\d{0,19}$/);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const credential = z.strictObject({
  name: z.string().regex(/^[a-z][a-z0-9-]{0,63}$/),
  key: digest,
  expiresAtMs: positive,
});
const schema = z.strictObject({
  kind: z.literal('popcorntv-server-retrieval-v1'),
  socketPath: path,
  credential,
  /** `search.sock` has its own named key (ADR-0049 amendment, D2). */
  searchCredential: credential,
  client: z.strictObject({
    installationId: z.string().regex(/^[a-f0-9]{16}$/),
    clientId: digest,
    storageId: z.uuid(),
    namespaceId: z.string().regex(/^net:\[[1-9]\d{0,19}\]$/),
  }),
  /** Containers of closed sessions, added by the start command from its root-owned history (S9). */
  closedContainers: z.array(digest).max(192).optional(),
  cacheRoot: path,
  writerRoots: z.array(path).min(1).max(1),
  ownerLimitBytes: positive,
  provisioningAllowanceBytes: positive,
  allocation: z.strictObject({
    device: numeric,
    inode: numeric,
    blockBytes: positive,
    hardBytes: positive,
    maximumPayloadBytes: positive,
    generationOverheadBytes: positive,
  }),
  adultProfiles: z
    .array(z.strictObject({ accountId: id, profileId: id, group: z.enum(['household', 'guest']) }))
    .min(1)
    .max(128),
  trackers: z.array(z.string().max(2048)).min(1).max(32),
  linkBytesPerSecond: rate,
  archiveMovie: z
    .strictObject({
      tmdbId: positive.max(2147483647),
      imdbId: z.string().regex(/^tt\d{7,10}$/),
      indexerId: positive.max(2147483647),
      identifier: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/),
      searchTitle: z.string().trim().min(1).max(256),
      infoHash: z.string().regex(/^[a-f0-9]{40}$/),
      payloadBytes: positive,
      filename: z
        .string()
        .max(255)
        .regex(/^[A-Za-z0-9][A-Za-z0-9_. -]*\.mp4$/),
    })
    .optional(),
});
export type RetrievalServerConfig = z.infer<typeof schema>;

export function parseRetrievalConfig(raw: string): RetrievalServerConfig {
  try {
    const value = schema.parse(JSON.parse(raw));
    if (
      new Set(value.adultProfiles.map((p) => p.accountId + ':' + p.profileId)).size !==
        value.adultProfiles.length ||
      value.writerRoots[0] !== value.cacheRoot ||
      value.closedContainers?.includes(value.client.clientId) ||
      value.linkBytesPerSecond < 2 ||
      value.searchCredential.name === value.credential.name ||
      value.searchCredential.key === value.credential.key
    )
      throw new Error('Inconsistent private retrieval configuration');
    for (const tracker of value.trackers) validateTracker(tracker);
    return value;
  } catch {
    // Do not surface rejected paths or credential values through schema diagnostics.
    throw new Error('Invalid private retrieval configuration');
  }
}

/** Why an enabled retrieval is off until the next server start. Safe to log: no path, no value. */
export type RetrievalOffReason =
  'configuration_missing' | 'configuration_refused' | 'startup_failed';

/** The checks of a retrieval start, in order; the log names the one that refused. */
export type RetrievalStartStep = 'metadata' | 'credential' | 'storage' | 'engine';

export interface LoadedRetrieval {
  readonly config: RetrievalServerConfig | null;
  readonly search: NativeSearchTransport | null;
  readonly off: RetrievalOffReason | null;
}

/**
 * All `null` when retrieval is not enabled. A missing or refused file, or an expired search
 * credential, gives its reason, so the local library still starts (#579); a wrong
 * `RETRIEVAL_ENABLED` is a setting mistake and throws.
 */
export async function loadRetrievalConfig(enabled: string | undefined): Promise<LoadedRetrieval> {
  if (enabled === undefined || enabled === '0') return { config: null, search: null, off: null };
  if (enabled !== '1') throw new Error('Invalid RETRIEVAL_ENABLED');
  try {
    const config = await readRetrievalConfig();
    // The relay shares the private directory, not the key; the engine holds the Prowlarr key.
    const search = createNativeSearchTransport({
      socketPath: join(dirname(config.socketPath), 'search.sock'),
      credential: {
        ...config.searchCredential,
        key: Buffer.from(config.searchCredential.key, 'hex'),
      },
    });
    return { config, search, off: null };
  } catch (error) {
    // log: n/a — `buildApp` logs the returned reason once the logger exists.
    const missing = (error as NodeJS.ErrnoException).code === 'ENOENT';
    return {
      config: null,
      search: null,
      off: missing ? 'configuration_missing' : 'configuration_refused',
    };
  }
}

/** Fixed operator-owned file. Discovery credentials alone never activate retrieval. */
export async function readRetrievalConfig(): Promise<RetrievalServerConfig> {
  const parent = '/etc/popcorntv';
  for (const name of ['/', '/etc', parent]) {
    // Parents first on purpose: the outermost unsafe directory refuses before any deeper read.
    const directory = await lstat(name); // NOSONAR
    if (!directory.isDirectory() || directory.uid !== 0 || (directory.mode & 0o022) !== 0)
      throw new Error('Unsafe retrieval configuration directory');
  }
  const file = await open(
    parent + '/retrieval-server.json',
    constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
  );
  try {
    const info = await file.stat();
    if (
      !info.isFile() ||
      info.uid !== 0 ||
      info.gid !== 1000 ||
      (info.mode & 0o7777) !== 0o440 ||
      info.nlink !== 1 ||
      info.size < 1 ||
      info.size > 65536
    )
      throw new Error('Unsafe retrieval configuration');
    const data = Buffer.alloc(info.size + 1);
    const { bytesRead } = await file.read(data, 0, data.length, 0);
    const after = await file.stat();
    if (bytesRead !== info.size || after.ctimeMs !== info.ctimeMs)
      throw new Error('Retrieval configuration changed');
    return parseRetrievalConfig(data.toString('utf8', 0, bytesRead));
  } finally {
    await file.close();
  }
}
