import { randomUUID } from 'node:crypto';
import {
  linkSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  renameSync,
  rmSync,
  statfsSync,
  symlinkSync,
  truncateSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, expect, it } from 'vitest';
import { openCacheFiles } from './cache-files.js';
import type { CacheFiles } from './cache-files.js';

const folders: string[] = [];
const adapters: CacheFiles[] = [];
afterEach(() => {
  adapters.splice(0).forEach((adapter) => adapter.close());
  folders.splice(0).forEach((folder) => rmSync(folder, { recursive: true, force: true }));
});

function fixture() {
  const folder = mkdtempSync(join(tmpdir(), 'popcorntv-owned-cache-'));
  folders.push(folder);
  const cache = join(folder, 'cache');
  const media = join(folder, 'media');
  mkdirSync(cache);
  mkdirSync(media);
  const files = openCacheFiles(cache, media, 65536);
  adapters.push(files);
  const id = randomUUID();
  return { folder, cache, media, files, id, path: join(cache, id, 'payload') };
}

it('creates an exclusive fixed payload, reads actual bytes and samples the cache volume', async () => {
  const h = fixture();
  const object = { id: h.id, cacheObject: h.files.create(h.id) };
  writeFileSync(h.path, 'synthetic content');

  const text = await h.files.read(h.id, object.cacheObject, async (file) => {
    const bytes = Buffer.alloc(17);
    const { bytesRead } = await file.read(bytes, 0, bytes.length, 0);
    return bytes.subarray(0, bytesRead).toString();
  });
  const sample = h.files.sample([object]);
  const fs = statfsSync(h.cache, { bigint: true });

  expect(text).toBe('synthetic content');
  expect(sample.space.volumeBytes).toBe(Number(fs.blocks * fs.bsize));
  expect(sample.space.availableBytes).toBeGreaterThan(0);
  expect(sample.allocated.get(h.id)).toBeGreaterThanOrEqual(512);
  expect(sample.space.cacheBytes).toBeGreaterThanOrEqual(sample.allocated.get(h.id) ?? Infinity);
  expect(() => h.files.create(h.id)).toThrow();
});

it('does not infer allocation or coverage from sparse logical length', () => {
  const h = fixture();
  const object = { id: h.id, cacheObject: h.files.create(h.id) };
  truncateSync(h.path, 1024 ** 3);

  const sample = h.files.sample([object]);

  expect(sample.allocated.get(h.id)).toBeLessThan(1024 ** 3);
});

it('counts orphan allocations but never adopts an unbound payload', () => {
  const h = fixture();
  h.files.create(h.id);
  writeFileSync(h.path, Buffer.alloc(8192));
  const before = h.files.sample([]);
  const unbound = h.files.sample([{ id: h.id, cacheObject: null }]);

  expect(before.space.cacheBytes).toBeGreaterThanOrEqual(8192);
  expect(before.allocated.size).toBe(0);
  expect(unbound.allocated.get(h.id)).toBe(0);
  expect(unbound.space.cacheBytes).toBe(before.space.cacheBytes);
});

it('keeps the original descriptor through payload pathname replacement', async () => {
  const h = fixture();
  const identity = h.files.create(h.id);
  writeFileSync(h.path, 'original');

  await h.files.read(h.id, identity, async (file) => {
    renameSync(h.path, join(h.folder, 'old-payload'));
    writeFileSync(h.path, 'replacement');
    const bytes = Buffer.alloc(8);
    await file.read(bytes, 0, 8, 0);
    expect(bytes.toString()).toBe('original');
  });

  await expect(h.files.read(h.id, identity, async () => undefined)).rejects.toThrow(
    'identity changed',
  );
  expect(() => h.files.sample([{ id: h.id, cacheObject: identity }])).toThrow('identity changed');
});

it('keeps the provisioned root descriptor when its pathname is replaced', async () => {
  const h = fixture();
  const object = { id: h.id, cacheObject: h.files.create(h.id) };
  writeFileSync(h.path, 'old');
  renameSync(h.cache, join(h.folder, 'held-cache'));
  symlinkSync(h.media, h.cache);

  expect(h.files.sample([object]).allocated.get(h.id)).toBeGreaterThan(0);
  await h.files.read(h.id, object.cacheObject, async (file) => {
    const bytes = Buffer.alloc(3);
    await file.read(bytes, 0, 3, 0);
    expect(bytes.toString()).toBe('old');
  });
});

it('rejects library overlap in either direction and symlinked root components', () => {
  const h = fixture();
  const nested = join(h.media, 'cache');
  mkdirSync(nested);
  expect(() => openCacheFiles(nested, h.media, 65536)).toThrow('overlaps permanent media');
  expect(() => openCacheFiles(h.media, nested, 65536)).toThrow('overlaps permanent media');
  expect(() => openCacheFiles(h.media, h.media, 65536)).toThrow('overlaps permanent media');
  const alias = join(h.folder, 'alias');
  symlinkSync(h.cache, alias);
  expect(() => openCacheFiles(alias, h.media, 65536)).toThrow();
  expect(() => openCacheFiles(h.cache, alias, 65536)).toThrow();
  for (const root of ['/', 'relative', `${h.cache}/`, `${h.cache}/../cache`])
    expect(() => openCacheFiles(root, null, 65536)).toThrow();
});

it('rejects traversal, hardlinks, payload symlinks, unknown content and missing owned files', async () => {
  const h = fixture();
  const identity = h.files.create(h.id);
  expect(() => h.files.create('../escape')).toThrow('Invalid cache generation');
  expect(() =>
    h.files.sample([
      { id: h.id, cacheObject: identity },
      { id: h.id, cacheObject: identity },
    ]),
  ).toThrow('Duplicate');
  linkSync(h.path, join(h.folder, 'linked'));
  await expect(h.files.read(h.id, identity, async () => undefined)).rejects.toThrow(
    'Unsafe cache object',
  );
  rmSync(join(h.folder, 'linked'));
  rmSync(h.path);
  expect(() => h.files.sample([{ id: h.id, cacheObject: identity }])).toThrow('missing');
  writeFileSync(join(h.media, 'film'), 'library');
  symlinkSync(join(h.media, 'film'), h.path);
  await expect(h.files.read(h.id, identity, async () => undefined)).rejects.toThrow();
  rmSync(h.path);
  writeFileSync(join(h.cache, h.id, 'unknown'), 'unowned');
  expect(() => h.files.sample([])).toThrow('Unknown cache content');
});

it('refuses symlinked generation directories without touching the target', () => {
  const h = fixture();
  symlinkSync(h.media, join(h.cache, h.id));
  expect(() => h.files.sample([])).toThrow();
  expect(() => h.files.create(h.id)).toThrow();
});

it('retains failed creation debris without adopting it and supports an explicit no-library root', () => {
  const h = fixture();
  const files = openCacheFiles(h.cache, null, 65536);
  adapters.push(files);
  mkdirSync(join(h.cache, h.id));
  expect(() => files.create(h.id)).toThrow();
  expect(files.sample([{ id: h.id, cacheObject: null }]).allocated.get(h.id)).toBe(0);
});

it('refuses closing during a reader and closes idempotently once it settles', async () => {
  const h = fixture();
  const identity = h.files.create(h.id);
  await h.files.read(h.id, identity, async () => {
    expect(() => h.files.close()).toThrow('readers still active');
  });
  h.files.close();
  h.files.close();
  expect(() => h.files.create(randomUUID())).toThrow('closed');
  expect(() => h.files.sample([])).toThrow('closed');
  await expect(h.files.read(h.id, identity, async () => undefined)).rejects.toThrow('closed');
});

it('refuses a new generation at the inventory limit before creating anything', () => {
  const h = fixture();
  for (let index = 0; index < 4096; index += 1) mkdirSync(join(h.cache, randomUUID()));
  expect(() => h.files.create(h.id)).toThrow('Cache inventory limit reached');
  expect(readdirSync(h.cache)).toHaveLength(4096);
  expect(readdirSync(h.cache)).not.toContain(h.id);
});
