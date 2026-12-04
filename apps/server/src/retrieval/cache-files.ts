import {
  constants,
  closeSync,
  fstatSync,
  fsyncSync,
  mkdirSync,
  openSync,
  readdirSync,
  statfsSync,
} from 'node:fs';
import type { BigIntStats } from 'node:fs';
import { open } from 'node:fs/promises';
import { isAbsolute, normalize } from 'node:path';
import type { CacheSpace } from './cache-policy.js';
import type { PreparationPieceReader } from './verified-ranges.js';

const DIRECTORY = constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW;
const READ = constants.O_RDONLY | constants.O_NONBLOCK | constants.O_NOFOLLOW;
const CREATE = constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const MAX_GENERATIONS = 4096;

/** Durable identity of the exclusively created payload, not a pathname authorization. */
export interface CacheFileIdentity {
  readonly device: string;
  readonly inode: string;
  readonly birthtimeNs: string;
}

/** The ledger passes all retained generations; null identities are never adopted from disk. */
export interface CacheObject {
  readonly id: string;
  readonly cacheObject: CacheFileIdentity | null;
}

/** A same-volume observation taken synchronously while the reservation transaction is held. */
export interface CacheSample {
  readonly space: CacheSpace;
  /** Owned directory + payload allocation per generation; shared-root blocks stay global. */
  readonly allocated: ReadonlyMap<string, number>;
}

/** Owned file boundary. Closing requires all asynchronous readers to have settled. */
export interface CacheFiles {
  /** Explicit deployment-qualified metadata allowance; it is not inferred from block size. */
  readonly provisioningAllowanceBytes: number;
  create(id: string): CacheFileIdentity;
  sample(objects: readonly CacheObject[]): CacheSample;
  read<T>(
    id: string,
    expected: CacheFileIdentity,
    use: (file: PreparationPieceReader) => Promise<T>,
  ): Promise<T>;
  close(): void;
}

function safeNumber(value: bigint): number {
  if (value < 0n || value > BigInt(Number.MAX_SAFE_INTEGER))
    throw new Error('Unsupported cache quantity');
  return Number(value);
}

function checkId(id: string): void {
  if (!UUID.test(id)) throw new Error('Invalid cache generation');
}

function walk(path: string): number[] {
  if (!isAbsolute(path) || normalize(path) !== path || (path !== '/' && path.endsWith('/')))
    throw new Error('Invalid cache root');
  const handles: number[] = [];
  try {
    handles.push(openSync('/', DIRECTORY));
    for (const component of path.slice(1).split('/').filter(Boolean)) {
      const parent = handles.at(-1);
      if (parent === undefined) throw new Error('Cache root unavailable');
      handles.push(openSync(`/proc/self/fd/${parent}/${component}`, DIRECTORY));
    }
    return handles;
  } catch (error) {
    handles.forEach(closeSync);
    throw error;
  }
}

function sameDirectory(a: number, b: number): boolean {
  const left = fstatSync(a, { bigint: true });
  const right = fstatSync(b, { bigint: true });
  return left.dev === right.dev && left.ino === right.ino;
}

function identity(stats: BigIntStats, device: bigint): CacheFileIdentity {
  if (!stats.isFile() || stats.dev !== device || stats.nlink !== 1n || stats.birthtimeNs <= 0n)
    throw new Error('Unsafe cache object');
  return {
    device: stats.dev.toString(),
    inode: stats.ino.toString(),
    birthtimeNs: stats.birthtimeNs.toString(),
  };
}

function matches(actual: CacheFileIdentity, expected: CacheFileIdentity): void {
  if (
    actual.device !== expected.device ||
    actual.inode !== expected.inode ||
    actual.birthtimeNs !== expected.birthtimeNs
  )
    throw new Error('Cache identity changed');
}

/**
 * Holds the pre-provisioned Linux root across path replacement. The declared library
 * root is mandatory (null explicitly means no library). Deployment separately proves
 * the dedicated filesystem/mount options and provisioning allowance. This adapter never
 * deletes or adopts files; the allowance is not inferred from a filesystem block size.
 */
export function openCacheFiles(
  cacheRoot: string,
  mediaRoot: string | null,
  provisioningAllowanceBytes: number,
): CacheFiles {
  if (!Number.isSafeInteger(provisioningAllowanceBytes) || provisioningAllowanceBytes < 1)
    throw new Error('A qualified cache provisioning allowance is required');
  if (process.platform !== 'linux' || cacheRoot === '/')
    throw new Error('Cache requires a dedicated Linux directory');
  const cache = walk(cacheRoot);
  const root = cache.at(-1);
  if (root === undefined) throw new Error('Cache root unavailable');
  let library: number[] = [];
  try {
    if (mediaRoot !== null) {
      library = walk(mediaRoot);
      const last = library.at(-1);
      if (
        last === undefined ||
        cache.some((fd) => sameDirectory(fd, last)) ||
        library.some((fd) => sameDirectory(fd, root))
      )
        throw new Error('Cache overlaps permanent media');
    }
  } catch (error) {
    cache.forEach(closeSync);
    throw error;
  } finally {
    library.forEach(closeSync);
  }
  cache.slice(0, -1).forEach(closeSync);
  const device = fstatSync(root, { bigint: true }).dev;
  let closed = false;
  let readers = 0;
  const available = (): void => {
    if (closed) throw new Error('Cache is closed');
  };
  const directory = (id: string): number => {
    available();
    checkId(id);
    const fd = openSync(`/proc/self/fd/${root}/${id}`, DIRECTORY);
    if (fstatSync(fd, { bigint: true }).dev !== device) {
      closeSync(fd);
      throw new Error('Cache generation changed device');
    }
    return fd;
  };

  return {
    provisioningAllowanceBytes,
    create(id) {
      available();
      checkId(id);
      mkdirSync(`/proc/self/fd/${root}/${id}`, { mode: 0o700 });
      const parent = directory(id);
      try {
        const fd = openSync(`/proc/self/fd/${parent}/payload`, CREATE, 0o600);
        try {
          const result = identity(fstatSync(fd, { bigint: true }), device);
          fsyncSync(fd);
          fsyncSync(parent);
          fsyncSync(root);
          return result;
        } finally {
          closeSync(fd);
        }
      } finally {
        closeSync(parent);
      }
    },
    sample(objects) {
      available();
      const known = new Map(objects.map((object) => [object.id, object.cacheObject]));
      if (known.size !== objects.length) throw new Error('Duplicate cache identity');
      objects.forEach((object) => checkId(object.id));
      const names = readdirSync(`/proc/self/fd/${root}`);
      if (names.length > MAX_GENERATIONS) throw new Error('Cache inventory limit exceeded');
      const allocated = new Map<string, number>();
      let total = fstatSync(root, { bigint: true }).blocks * 512n;
      for (const name of names) {
        const parent = directory(name);
        try {
          const directoryBytes = fstatSync(parent, { bigint: true }).blocks * 512n;
          total += directoryBytes;
          const children = readdirSync(`/proc/self/fd/${parent}`);
          if (children.some((child) => child !== 'payload'))
            throw new Error('Unknown cache content');
          if (children.length === 0) continue;
          const fd = openSync(`/proc/self/fd/${parent}/payload`, READ);
          try {
            const stat = fstatSync(fd, { bigint: true });
            const actual = identity(stat, device);
            total += stat.blocks * 512n;
            const expected = known.get(name);
            if (expected) {
              matches(actual, expected);
              allocated.set(name, safeNumber(directoryBytes + stat.blocks * 512n));
            }
          } finally {
            closeSync(fd);
          }
        } finally {
          closeSync(parent);
        }
      }
      for (const object of objects) {
        if (object.cacheObject && !allocated.has(object.id))
          throw new Error('Owned cache object missing');
        if (!object.cacheObject) allocated.set(object.id, 0);
      }
      const volume = statfsSync(`/proc/self/fd/${root}`, { bigint: true });
      return {
        space: {
          volumeBytes: safeNumber(volume.blocks * volume.bsize),
          availableBytes: safeNumber(volume.bavail * volume.bsize),
          cacheBytes: safeNumber(total),
        },
        allocated,
      };
    },
    async read(id, expected, use) {
      const parent = directory(id);
      readers++;
      try {
        const file = await open(`/proc/self/fd/${parent}/payload`, READ);
        try {
          matches(identity(await file.stat({ bigint: true }), device), expected);
          return await use(file);
        } finally {
          await file.close();
        }
      } finally {
        readers--;
        closeSync(parent);
      }
    },
    close() {
      if (readers) throw new Error('Cache readers still active');
      if (!closed) {
        closeSync(root);
        closed = true;
      }
    },
  };
}
