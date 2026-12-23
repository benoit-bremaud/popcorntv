import {
  constants,
  closeSync,
  fstatSync,
  fsyncSync,
  mkdirSync,
  openSync,
  readdirSync,
  statfsSync,
  lstatSync,
  renameSync,
  unlinkSync,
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
  readonly directoryInode: string;
  readonly directoryBirthtimeNs: string;
}

/** The ledger passes all retained generations; null identities are never adopted from disk. */
export interface CacheObject {
  readonly id: string;
  readonly cacheObject: CacheFileIdentity | null;
  /** A lost writer response may leave this generation empty and unbound. */
  readonly creating?: boolean;
  readonly evicting?: boolean;
}

/** Verified backend bind roots must exclude this pre-provisioned server-only quarantine. */
export interface CacheEvictionRoots {
  readonly quarantineRoot: string;
  readonly writerRoots: readonly string[];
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
  allocationRoot(): {
    readonly device: string;
    readonly inode: string;
    readonly blockBytes: number;
  };
  readonly readonlyPayloads: boolean;
  /** Check a writer receipt against the sole empty payload at this generation. */
  verifyCreated(
    id: string,
    expected: Pick<CacheFileIdentity, 'device' | 'directoryInode' | 'inode'>,
  ): CacheFileIdentity;
  create(id: string): CacheFileIdentity;
  sample(objects: readonly CacheObject[]): CacheSample;
  canCancelEviction(id: string, expected: CacheFileIdentity): boolean;
  removePayload(id: string, expected: CacheFileIdentity): number;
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

function identity(stats: BigIntStats, device: bigint, parent: BigIntStats): CacheFileIdentity {
  if (
    !stats.isFile() ||
    stats.dev !== device ||
    stats.nlink !== 1n ||
    stats.birthtimeNs <= 0n ||
    parent.birthtimeNs <= 0n
  )
    throw new Error('Unsafe cache object');
  return {
    device: stats.dev.toString(),
    inode: stats.ino.toString(),
    birthtimeNs: stats.birthtimeNs.toString(),
    directoryInode: parent.ino.toString(),
    directoryBirthtimeNs: parent.birthtimeNs.toString(),
  };
}

function matches(actual: CacheFileIdentity, expected: CacheFileIdentity): void {
  if (
    actual.device !== expected.device ||
    actual.inode !== expected.inode ||
    actual.birthtimeNs !== expected.birthtimeNs ||
    actual.directoryInode !== expected.directoryInode ||
    actual.directoryBirthtimeNs !== expected.directoryBirthtimeNs
  )
    throw new Error('Cache identity changed');
}

/** Refuses a cache root that contains, or sits inside, the permanent library. */
function assertOutsideLibrary(cache: readonly number[], root: number, mediaRoot: string): void {
  const library = walk(mediaRoot);
  try {
    const last = library.at(-1);
    if (
      last === undefined ||
      cache.some((fd) => sameDirectory(fd, last)) ||
      library.some((fd) => sameDirectory(fd, root))
    )
      throw new Error('Cache overlaps permanent media');
  } finally {
    library.forEach(closeSync);
  }
}

/** Refuses a quarantine that overlaps `path` either way. */
function assertDisjoint(path: string, handles: readonly number[], last: number): void {
  const other = walk(path);
  try {
    const end = other.at(-1);
    if (
      end === undefined ||
      other.some((fd) => sameDirectory(fd, last)) ||
      handles.some((fd) => sameDirectory(fd, end))
    )
      throw new Error('Quarantine overlaps a writable or library root');
  } finally {
    other.forEach(closeSync);
  }
}

/** Opens the private quarantine root on the cache device and returns its held descriptor. */
function openQuarantine(
  roots: CacheEvictionRoots,
  permanent: readonly string[],
  device: bigint,
): number {
  if (roots.writerRoots.length === 0) throw new Error('Backend writable roots are undeclared');
  const handles = walk(roots.quarantineRoot);
  const last = handles.at(-1);
  if (last === undefined) throw new Error('Quarantine unavailable');
  let kept: number | undefined;
  try {
    const stat = fstatSync(last, { bigint: true });
    if (
      stat.dev !== device ||
      (stat.mode & 0o077n) !== 0n ||
      stat.uid !== BigInt(process.getuid?.() ?? -1)
    )
      throw new Error('Quarantine must be private on the cache device');
    for (const path of [...permanent, ...roots.writerRoots]) assertDisjoint(path, handles, last);
    const slot = openSync(`/proc/self/fd/${last}/pending`, DIRECTORY);
    try {
      if (fstatSync(slot, { bigint: true }).dev !== device)
        throw new Error('Quarantine slot changed device');
    } finally {
      closeSync(slot);
    }
    kept = last;
    return last;
  } finally {
    handles.filter((fd) => fd !== kept).forEach(closeSync);
  }
}

/**
 * Holds the pre-provisioned Linux root across path replacement. The declared library
 * root is mandatory (null explicitly means no library). Deployment separately proves
 * the dedicated filesystem/mount options and provisioning allowance. Only removePayload
 * deletes, after private quarantine and identity checks. Unknown files are never adopted.
 */
export function openCacheFiles(
  cacheRoot: string,
  mediaRoot: string | null,
  provisioningAllowanceBytes: number,
  evictionRoots?: CacheEvictionRoots,
  { readonlyPayloads = false }: { readonly readonlyPayloads?: boolean } = {},
): CacheFiles {
  if (readonlyPayloads && evictionRoots)
    throw new Error('Read-only cache cannot use local quarantine');
  if (!Number.isSafeInteger(provisioningAllowanceBytes) || provisioningAllowanceBytes < 1)
    throw new Error('A qualified cache provisioning allowance is required');
  if (process.platform !== 'linux' || cacheRoot === '/')
    throw new Error('Cache requires a dedicated Linux directory');
  const cache = walk(cacheRoot);
  const root = cache.at(-1);
  if (root === undefined) throw new Error('Cache root unavailable');
  try {
    if (mediaRoot !== null) assertOutsideLibrary(cache, root, mediaRoot);
  } catch (error) {
    cache.forEach(closeSync);
    throw error;
  }
  cache.slice(0, -1).forEach(closeSync);
  const device = fstatSync(root, { bigint: true }).dev;
  let quarantine: number | undefined;
  try {
    if (evictionRoots) {
      const permanent = mediaRoot === null ? [cacheRoot] : [cacheRoot, mediaRoot];
      quarantine = openQuarantine(evictionRoots, permanent, device);
    }
  } catch (error) {
    closeSync(root);
    throw error;
  }
  let closed = false;
  let readers = 0;
  const reading = new Map<string, number>();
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
  const slot = (): number => {
    available();
    if (quarantine === undefined) throw new Error('Cache quarantine is not configured');
    const fd = openSync(`/proc/self/fd/${quarantine}/pending`, DIRECTORY);
    if (fstatSync(fd, { bigint: true }).dev !== device) {
      closeSync(fd);
      throw new Error('Quarantine slot changed device');
    }
    return fd;
  };
  const sameGenerationDirectory = (fd: number, expected: CacheFileIdentity): void => {
    const stat = fstatSync(fd, { bigint: true });
    if (
      stat.dev.toString() !== expected.device ||
      stat.ino.toString() !== expected.directoryInode ||
      stat.birthtimeNs.toString() !== expected.directoryBirthtimeNs
    )
      throw new Error('Cache directory identity changed');
  };
  const exists = (id: string): boolean =>
    lstatSync(`/proc/self/fd/${root}/${id}`, { throwIfNoEntry: false }) !== undefined;
  /** Allocated bytes of one generation directory; records owned ones in `allocated`. */
  const sampleGeneration = (
    name: string,
    known: ReadonlyMap<string, CacheObject>,
    allocated: Map<string, number>,
  ): bigint => {
    const parent = directory(name);
    try {
      const directoryBytes = fstatSync(parent, { bigint: true }).blocks * 512n;
      const children = readdirSync(`/proc/self/fd/${parent}`);
      if (children.some((child) => child !== 'payload')) throw new Error('Unknown cache content');
      const object = known.get(name);
      // Only an outstanding creation may have stopped between mkdir and opening the payload.
      if (readonlyPayloads && !object?.creating && (!object?.cacheObject || !children.length))
        throw new Error('Unexpected cache generation');
      if (children.length === 0) return directoryBytes;
      const fd = openSync(`/proc/self/fd/${parent}/payload`, READ);
      try {
        const stat = fstatSync(fd, { bigint: true });
        const actual = identity(stat, device, fstatSync(parent, { bigint: true }));
        const bytes = directoryBytes + stat.blocks * 512n;
        if (readonlyPayloads && object?.creating && stat.size !== 0n)
          throw new Error('Created payload is not empty');
        const expected = object?.cacheObject;
        if (expected) {
          matches(actual, expected);
          allocated.set(name, safeNumber(bytes));
        }
        return bytes;
      } finally {
        closeSync(fd);
      }
    } finally {
      closeSync(parent);
    }
  };
  const quarantinedPayloadBytes = (
    fd: number,
    stat: BigIntStats,
    expected: CacheFileIdentity,
  ): bigint => {
    const payload = openSync(`/proc/self/fd/${fd}/payload`, READ);
    try {
      const data = fstatSync(payload, { bigint: true });
      matches(identity(data, device, stat), expected);
      return data.blocks * 512n;
    } finally {
      closeSync(payload);
    }
  };
  /** Allocated bytes of the quarantine; charges a quarantined eviction to its generation. */
  const sampleQuarantine = (
    pending: readonly CacheObject[],
    allocated: Map<string, number>,
  ): bigint => {
    if (quarantine === undefined) {
      if (pending.length) throw new Error('Cache quarantine is not configured');
      return 0n;
    }
    if (readdirSync(`/proc/self/fd/${quarantine}`).some((name) => name !== 'pending'))
      throw new Error('Unknown quarantine content');
    const rootBytes = fstatSync(quarantine, { bigint: true }).blocks * 512n;
    const fd = slot();
    try {
      const stat = fstatSync(fd, { bigint: true });
      const slotBytes = stat.blocks * 512n;
      const children = readdirSync(`/proc/self/fd/${fd}`);
      if (children.some((name) => name !== 'payload'))
        throw new Error('Unknown quarantine content');
      const object = pending[0];
      if (!object || exists(object.id)) {
        if (children.length) throw new Error('Unclaimed quarantine content');
        return rootBytes + slotBytes;
      }
      if (!object.cacheObject) throw new Error('Unbound cache eviction');
      sameGenerationDirectory(fd, object.cacheObject);
      const payloadBytes = children.length
        ? quarantinedPayloadBytes(fd, stat, object.cacheObject)
        : 0n;
      allocated.set(object.id, safeNumber(slotBytes + payloadBytes));
      return rootBytes + slotBytes + payloadBytes;
    } finally {
      closeSync(fd);
    }
  };

  return {
    provisioningAllowanceBytes,
    readonlyPayloads,
    verifyCreated(id, expected) {
      const parent = directory(id);
      try {
        const children = readdirSync(`/proc/self/fd/${parent}`);
        if (children.length !== 1 || children[0] !== 'payload')
          throw new Error('Unexpected cache generation');
        const fd = openSync(`/proc/self/fd/${parent}/payload`, READ);
        try {
          const stat = fstatSync(fd, { bigint: true });
          const actual = identity(stat, device, fstatSync(parent, { bigint: true }));
          if (
            actual.device !== expected.device ||
            actual.directoryInode !== expected.directoryInode ||
            actual.inode !== expected.inode
          )
            throw new Error('Cache identity changed');
          if (stat.size !== 0n) throw new Error('Created payload is not empty');
          return actual;
        } finally {
          closeSync(fd);
        }
      } finally {
        closeSync(parent);
      }
    },
    allocationRoot() {
      available();
      const info = fstatSync(root, { bigint: true });
      const volume = statfsSync(`/proc/self/fd/${root}`, { bigint: true });
      return {
        device: info.dev.toString(),
        inode: info.ino.toString(),
        blockBytes: safeNumber(volume.bsize),
      };
    },
    create(id) {
      available();
      if (readonlyPayloads) throw new Error('Read-only cache');
      checkId(id);
      // Refuse before any mutation: an over-limit directory would make every later sample throw.
      if (readdirSync(`/proc/self/fd/${root}`).length >= MAX_GENERATIONS)
        throw new Error('Cache inventory limit reached');
      mkdirSync(`/proc/self/fd/${root}/${id}`, { mode: 0o700 });
      const parent = directory(id);
      try {
        const fd = openSync(`/proc/self/fd/${parent}/payload`, CREATE, 0o600);
        try {
          const result = identity(
            fstatSync(fd, { bigint: true }),
            device,
            fstatSync(parent, { bigint: true }),
          );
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
      const known = new Map(objects.map((object) => [object.id, object]));
      if (known.size !== objects.length) throw new Error('Duplicate cache identity');
      objects.forEach((object) => checkId(object.id));
      const names = readdirSync(`/proc/self/fd/${root}`);
      if (names.length > MAX_GENERATIONS) throw new Error('Cache inventory limit exceeded');
      const allocated = new Map<string, number>();
      let total = fstatSync(root, { bigint: true }).blocks * 512n;
      const pending = objects.filter((object) => object.evicting);
      if (pending.length > 1) throw new Error('Multiple cache evictions');
      for (const name of names) total += sampleGeneration(name, known, allocated);
      total += sampleQuarantine(pending, allocated);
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
    canCancelEviction(id, expected) {
      available();
      checkId(id);
      if (readonlyPayloads || !exists(id)) return false;
      const pending = slot();
      try {
        if (readdirSync(`/proc/self/fd/${pending}`).length) return false;
      } finally {
        closeSync(pending);
      }
      const parent = directory(id);
      try {
        sameGenerationDirectory(parent, expected);
        const fd = openSync(`/proc/self/fd/${parent}/payload`, READ);
        try {
          matches(
            identity(fstatSync(fd, { bigint: true }), device, fstatSync(parent, { bigint: true })),
            expected,
          );
        } finally {
          closeSync(fd);
        }
        return true;
      } finally {
        closeSync(parent);
      }
    },
    removePayload(id, expected) {
      available();
      if (readonlyPayloads) throw new Error('Read-only cache');
      checkId(id);
      if (reading.get(id)) throw new Error('Cache reader is active');
      if (quarantine === undefined) throw new Error('Cache quarantine is not configured');
      if (exists(id)) {
        if (!this.canCancelEviction(id, expected)) throw new Error('Cache eviction is ambiguous');
        // The fixed empty slot already exists. Replace only this private empty directory.
        renameSync(`/proc/self/fd/${root}/${id}`, `/proc/self/fd/${quarantine}/pending`);
      }
      // Retry the rename barriers even when a previous process already moved the directory.
      fsyncSync(root);
      fsyncSync(quarantine);
      const pending = slot();
      try {
        sameGenerationDirectory(pending, expected);
        const children = readdirSync(`/proc/self/fd/${pending}`);
        if (children.some((name) => name !== 'payload'))
          throw new Error('Unknown quarantine content');
        if (!children.length) {
          // An earlier unlink may have succeeded before its durability barrier failed.
          fsyncSync(pending);
          fsyncSync(quarantine);
          return 0;
        }
        const fd = openSync(`/proc/self/fd/${pending}/payload`, READ);
        let bytes: number;
        try {
          const stat = fstatSync(fd, { bigint: true });
          matches(identity(stat, device, fstatSync(pending, { bigint: true })), expected);
          bytes = safeNumber(stat.blocks * 512n);
          unlinkSync(`/proc/self/fd/${pending}/payload`);
        } finally {
          closeSync(fd);
        }
        fsyncSync(pending);
        fsyncSync(quarantine);
        return bytes;
      } finally {
        closeSync(pending);
      }
    },
    async read(id, expected, use) {
      const parent = directory(id);
      readers++;
      reading.set(id, (reading.get(id) ?? 0) + 1);
      try {
        const file = await open(`/proc/self/fd/${parent}/payload`, READ);
        try {
          matches(
            identity(
              await file.stat({ bigint: true }),
              device,
              fstatSync(parent, { bigint: true }),
            ),
            expected,
          );
          return await use(file);
        } finally {
          await file.close();
        }
      } finally {
        readers--;
        const count = (reading.get(id) ?? 1) - 1;
        if (count) reading.set(id, count);
        else reading.delete(id);
        closeSync(parent);
      }
    },
    close() {
      if (readers) throw new Error('Cache readers still active');
      if (!closed) {
        closeSync(root);
        if (quarantine !== undefined) closeSync(quarantine);
        closed = true;
      }
    },
  };
}
