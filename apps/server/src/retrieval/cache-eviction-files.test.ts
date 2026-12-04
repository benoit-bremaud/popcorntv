import { randomUUID } from 'node:crypto';
import type { renameSync as RenameSync, fsyncSync as FsyncSync } from 'node:fs';
import {
  chmodSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  renameSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { afterEach, expect, it, vi } from 'vitest';
import { openCacheFiles } from './cache-files.js';
import type { CacheFiles } from './cache-files.js';

const faults = vi.hoisted(() => ({
  afterRename: undefined as (() => void) | undefined,
  sync: undefined as (() => void) | undefined,
}));
// Only syscall boundaries are wrapped; files, identities and the domain logic stay real.
vi.mock('node:fs', async (importOriginal) => {
  const actual = await importOriginal<{
    renameSync: typeof RenameSync;
    fsyncSync: typeof FsyncSync;
  }>();
  return {
    ...actual,
    renameSync: (...args: Parameters<typeof actual.renameSync>) => {
      actual.renameSync(...args);
      faults.afterRename?.();
    },
    fsyncSync: (...args: Parameters<typeof actual.fsyncSync>) => {
      faults.sync?.();
      actual.fsyncSync(...args);
    },
  };
});

const adapters: CacheFiles[] = [];
const folders: string[] = [];
afterEach(() => {
  faults.afterRename = undefined;
  faults.sync = undefined;
  adapters.splice(0).forEach((adapter) => adapter.close());
  folders.splice(0).forEach((folder) => rmSync(folder, { recursive: true, force: true }));
});
function fixture() {
  const folder = mkdtempSync(join(tmpdir(), 'popcorntv-quarantine-'));
  folders.push(folder);
  const root = join(folder, 'cache');
  const quarantine = join(folder, 'private');
  const media = join(folder, 'media');
  for (const dir of [root, quarantine, media, join(quarantine, 'pending')])
    mkdirSync(dir, { mode: 0o700 });
  const options = { quarantineRoot: quarantine, writerRoots: [root] };
  const files = openCacheFiles(root, media, 65536, options);
  adapters.push(files);
  const id = randomUUID();
  const identity = files.create(id);
  const payload = join(root, id, 'payload');
  const pending = join(quarantine, 'pending', 'payload');
  writeFileSync(payload, 'synthetic');
  writeFileSync(join(media, 'library'), 'keep');
  return { folder, root, quarantine, media, options, files, id, identity, payload, pending };
}

it('removes only the bound payload and reuses the precreated empty slot', () => {
  const h = fixture();
  const before = h.files.sample([{ id: h.id, cacheObject: h.identity }]).space.cacheBytes;
  expect(h.files.removePayload(h.id, h.identity)).toBeGreaterThan(0);
  expect(h.files.removePayload(h.id, h.identity)).toBe(0);
  expect(readdirSync(join(h.quarantine, 'pending'))).toEqual([]);
  expect(readdirSync(h.root)).toEqual([]);
  expect(h.files.sample([]).space.cacheBytes).toBeLessThan(before);
  expect(readFileSync(join(h.media, 'library'), 'utf8')).toBe('keep');
  const next = randomUUID();
  const identity = h.files.create(next);
  writeFileSync(join(h.root, next, 'payload'), 'next');
  expect(h.files.removePayload(next, identity)).toBeGreaterThan(0);
});

it('counts quarantined bytes and an empty tombstone while its intent is retained', () => {
  const h = fixture();
  renameSync(join(h.root, h.id), join(h.quarantine, 'pending'));
  expect(h.files.canCancelEviction(h.id, h.identity)).toBe(false);
  expect(() => h.files.sample([{ id: h.id, cacheObject: h.identity }])).toThrow('Unclaimed');
  expect(
    h.files.sample([{ id: h.id, cacheObject: h.identity, evicting: true }]).allocated.get(h.id),
  ).toBeGreaterThan(0);
  h.files.removePayload(h.id, h.identity);
  expect(
    h.files.sample([{ id: h.id, cacheObject: h.identity, evicting: true }]).allocated.get(h.id),
  ).toBeGreaterThanOrEqual(0);
});

it('blocks direct active readers even when they have no ledger pin', async () => {
  const h = fixture();
  await h.files.read(h.id, h.identity, async () => {
    expect(() => h.files.removePayload(h.id, h.identity)).toThrow('reader is active');
  });
  expect(readFileSync(h.payload, 'utf8')).toBe('synthetic');
});

it('preserves a payload substituted immediately after the atomic move', () => {
  const h = fixture();
  faults.afterRename = () => {
    faults.afterRename = undefined;
    renameSync(h.pending, join(h.folder, 'old'));
    writeFileSync(h.pending, 'unowned');
  };
  expect(() => h.files.removePayload(h.id, h.identity)).toThrow('identity changed');
  expect(readFileSync(h.pending, 'utf8')).toBe('unowned');
});

it('rejects a replaced generation directory even if it contains the original payload', () => {
  const h = fixture();
  const moved = join(h.folder, 'moved');
  renameSync(join(h.root, h.id), moved);
  mkdirSync(join(h.root, h.id));
  renameSync(join(moved, 'payload'), h.payload);
  expect(() => h.files.removePayload(h.id, h.identity)).toThrow('directory identity');
  expect(readFileSync(h.payload, 'utf8')).toBe('synthetic');
});

it.each([3, 4])(
  'retries failed post-unlink durability barrier %s before accepting an empty slot',
  (failure) => {
    const h = fixture();
    let calls = 0;
    faults.sync = () => {
      if (++calls === failure) throw new Error('fsync unavailable');
    };
    expect(() => h.files.removePayload(h.id, h.identity)).toThrow('fsync unavailable');
    expect(readdirSync(join(h.quarantine, 'pending'))).toEqual([]);
    calls = 0;
    expect(() => h.files.removePayload(h.id, h.identity)).toThrow('fsync unavailable');
    faults.sync = undefined;
    expect(h.files.removePayload(h.id, h.identity)).toBe(0);
  },
);

it('refuses unsafe quarantine topology, access permissions and an undeclared slot', () => {
  const h = fixture();
  for (const writerRoots of [[], [h.folder], [h.quarantine]])
    expect(() => openCacheFiles(h.root, h.media, 65536, { ...h.options, writerRoots })).toThrow();
  expect(() => openCacheFiles(h.root, h.folder, 65536, h.options)).toThrow();
  chmodSync(h.quarantine, 0o755);
  expect(() => openCacheFiles(h.root, h.media, 65536, h.options)).toThrow('private');
  chmodSync(h.quarantine, 0o700);
  rmSync(join(h.quarantine, 'pending'), { recursive: true });
  expect(() => openCacheFiles(h.root, h.media, 65536, h.options)).toThrow();
});

it('refuses unknown children, slot symlinks and simultaneous eviction identities', () => {
  const h = fixture();
  writeFileSync(join(h.quarantine, 'unknown'), 'keep');
  expect(() => h.files.sample([])).toThrow('Unknown quarantine content');
  rmSync(join(h.quarantine, 'unknown'));
  expect(() =>
    h.files.sample([
      { id: h.id, cacheObject: h.identity, evicting: true },
      { id: randomUUID(), cacheObject: null, evicting: true },
    ]),
  ).toThrow('Multiple');
  rmSync(join(h.quarantine, 'pending'), { recursive: true });
  symlinkSync(h.media, join(h.quarantine, 'pending'));
  expect(() => h.files.removePayload(h.id, h.identity)).toThrow();
  expect(readFileSync(h.payload, 'utf8')).toBe('synthetic');
});
