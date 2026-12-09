import { constants } from 'node:fs';
import { isUtf8 } from 'node:buffer';
import type { BigIntStats } from 'node:fs';
import { open, opendir } from 'node:fs/promises';
import type { FileHandle } from 'node:fs/promises';
import { extname, isAbsolute, normalize } from 'node:path';
import type { VersionEvidence } from '@popcorntv/shared';
import { createFfprobe } from '../library/ffprobe.js';
import type { Prober } from '../library/ffprobe.js';
import { SUPPORTED_EXTENSIONS } from '../library/scanner.js';
import { hasControlChar } from '../library/path-guard.js';

/** Complete transport inventory, including files that the transport did not download. */
export interface SourceFile {
  readonly path: string;
  /** Trusted association/language metadata; a subtitle name alone is never language proof. */
  readonly subtitle?: { readonly videoPath: string; readonly language: string | null };
}

/** Categorical failures contain neither source names nor ffprobe's raw stderr. */
export type SourceRejectionReason =
  | 'invalid_inventory'
  | 'unsupported_file'
  | 'unsafe_file'
  | 'inventory_mismatch'
  | 'probe_failed'
  | 'invalid_media'
  | 'source_changed';

/** A snapshot of inspected videos, not a playback lease or verified-piece authorization. */
export type SourceAdmission =
  | { readonly state: 'rejected'; readonly reason: SourceRejectionReason }
  | {
      readonly state: 'accepted';
      readonly videos: readonly { readonly path: string; readonly evidence: VersionEvidence }[];
    };

interface InspectedFile {
  readonly handle: FileHandle;
  readonly before: BigIntStats;
  readonly path: string;
  readonly kind: 'video' | 'subtitle';
}

const MAX_ENTRIES = 256;
const MAX_DEPTH = 8;
const DIRECTORY_FLAGS = constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW;

class AdmissionError extends Error {
  constructor(readonly reason: SourceRejectionReason) {
    super(reason);
  }
}

function fileKind(path: string): 'video' | 'subtitle' {
  const extension = extname(path).toLowerCase();
  if (SUPPORTED_EXTENSIONS.has(extension)) return 'video';
  if (extension === '.srt' || extension === '.vtt') return 'subtitle';
  throw new AdmissionError('unsupported_file');
}

function validPath(path: string): boolean {
  return (
    path.length > 0 &&
    path.length <= 4096 &&
    !path.includes('\\') &&
    !hasControlChar(path) &&
    path.split('/').every((part) => part !== '' && part !== '.' && part !== '..')
  );
}

function inventoryOf(files: readonly SourceFile[]): Map<string, SourceFile> {
  if (files.length === 0 || files.length > MAX_ENTRIES)
    throw new AdmissionError('invalid_inventory');
  const inventory = new Map<string, SourceFile>();
  for (const file of files) {
    if (!validPath(file.path) || inventory.has(file.path))
      throw new AdmissionError('invalid_inventory');
    const kind = fileKind(file.path);
    if (kind === 'video' && file.subtitle) throw new AdmissionError('invalid_inventory');
    inventory.set(file.path, file);
  }
  for (const file of files) {
    if (
      file.subtitle &&
      (!inventory.has(file.subtitle.videoPath) || fileKind(file.subtitle.videoPath) !== 'video')
    )
      throw new AdmissionError('invalid_inventory');
  }
  return inventory;
}

/** Open every root component without following symlinks, as in the owned cache of #311. */
async function openRoot(root: string, handles: FileHandle[]): Promise<FileHandle> {
  if (process.platform !== 'linux' || !isAbsolute(root) || root === '/' || normalize(root) !== root)
    throw new AdmissionError('unsafe_file');
  const directory = await open('/', DIRECTORY_FLAGS);
  handles.push(directory);
  const components = root.slice(1).split('/');
  const next = async (parent: FileHandle, index: number): Promise<FileHandle> => {
    const component = components[index];
    if (component === undefined) return parent;
    const child = await open(`/proc/self/fd/${parent.fd}/${component}`, DIRECTORY_FLAGS);
    handles.push(child);
    return next(child, index + 1);
  };
  return next(directory, 0);
}

function unchanged(a: BigIntStats, b: BigIntStats): boolean {
  return (
    a.dev === b.dev &&
    a.ino === b.ino &&
    a.size === b.size &&
    a.mtimeNs === b.mtimeNs &&
    a.ctimeNs === b.ctimeNs &&
    a.nlink === b.nlink
  );
}

async function verifySnapshots(
  snapshots: readonly { readonly handle: FileHandle; readonly before: BigIntStats }[],
  index = 0,
): Promise<void> {
  const snapshot = snapshots[index];
  if (!snapshot) return;
  if (!unchanged(snapshot.before, await snapshot.handle.stat({ bigint: true })))
    throw new AdmissionError('source_changed');
  await verifySnapshots(snapshots, index + 1);
}

/** Walk the entire local snapshot, not just the paths a caller elects to probe. */
async function inspectTree(
  directory: FileHandle,
  prefix: string,
  handles: FileHandle[],
  files: InspectedFile[],
  snapshots: { handle: FileHandle; before: BigIntStats }[],
  budget: { entries: number },
): Promise<void> {
  if (prefix.split('/').length - 1 > MAX_DEPTH) throw new AdmissionError('invalid_inventory');
  const before = await directory.stat({ bigint: true });
  snapshots.push({ handle: directory, before });
  // latin1 preserves every filename byte; default UTF-8 decoding silently replaces bad bytes.
  const listing = await opendir(`/proc/self/fd/${directory.fd}`, { encoding: 'latin1' });
  try {
    const next = async (): Promise<void> => {
      const entry = await listing.read();
      if (!entry) return;
      budget.entries += 1;
      if (budget.entries > MAX_ENTRIES) throw new AdmissionError('invalid_inventory');
      const bytes = Buffer.from(entry.name, 'latin1');
      if (!isUtf8(bytes)) throw new AdmissionError('invalid_inventory');
      const name = bytes.toString('utf8');
      const path = prefix + name;
      if (!validPath(path)) throw new AdmissionError('invalid_inventory');
      if (!entry.isDirectory() && !entry.isFile()) throw new AdmissionError('unsafe_file');
      const kind = entry.isDirectory() ? undefined : fileKind(path);
      const handle = await open(
        `/proc/self/fd/${directory.fd}/${name}`,
        entry.isDirectory()
          ? DIRECTORY_FLAGS
          : constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
      );
      handles.push(handle);
      const stat = await handle.stat({ bigint: true });
      if (stat.dev !== before.dev) throw new AdmissionError('unsafe_file');
      if (kind === undefined) {
        await inspectTree(handle, path + '/', handles, files, snapshots, budget);
      } else {
        if (!stat.isFile() || stat.nlink !== 1n || stat.size <= 0n)
          throw new AdmissionError('unsafe_file');
        files.push({ handle, before: stat, path, kind });
      }
      await next();
    };
    await next();
  } finally {
    await listing.close();
  }
}

async function probeFiles(
  files: readonly InspectedFile[],
  inventory: ReadonlyMap<string, SourceFile>,
  originalLanguage: string | null,
  probes: { readonly video: Prober; readonly subtitle: Prober },
  index = 0,
  videos: { path: string; evidence: VersionEvidence }[] = [],
): Promise<{ path: string; evidence: VersionEvidence }[]> {
  const file = files[index];
  if (!file) return videos;
  let result;
  try {
    // The child opens the held inode, even if its directory entry is replaced meanwhile.
    result = await probes[file.kind](`/proc/${process.pid}/fd/${file.handle.fd}`);
  } catch {
    // log: n/a — categorical rejection returned below; raw process errors contain source paths.
    throw new AdmissionError('probe_failed');
  }
  const hasVideo = result.streams.some((stream) => stream.type === 'video');
  const subtitlesOnly =
    result.streams.length > 0 && result.streams.every((s) => s.type === 'subtitle');
  if (file.kind === 'video' ? !hasVideo : !subtitlesOnly) throw new AdmissionError('invalid_media');
  if (file.kind === 'video') {
    const externalSubtitleLanguages = [...inventory.values()]
      .filter((item) => item.subtitle?.videoPath === file.path)
      .map((item) => item.subtitle?.language ?? null);
    videos.push({
      path: file.path,
      evidence: { streams: result.streams, originalLanguage, externalSubtitleLanguages },
    });
  }
  return probeFiles(files, inventory, originalLanguage, probes, index + 1, videos);
}

/**
 * Inspect a complete, isolated local snapshot against the transport's complete manifest.
 * The caller owns the snapshot and must keep it immutable until this call finishes.
 * All accepted files are probed serially; unknown files reject the source before probing.
 * No retrieval is started. A later generation must revalidate its own inode/verified ranges.
 */
export async function admitSource(
  root: string,
  manifest: readonly SourceFile[],
  originalLanguage: string | null,
  probes: { readonly video: Prober; readonly subtitle: Prober },
): Promise<SourceAdmission> {
  const handles: FileHandle[] = [];
  try {
    const inventory = inventoryOf(manifest);
    const directory = await openRoot(root, handles);
    const files: InspectedFile[] = [];
    const snapshots: { handle: FileHandle; before: BigIntStats }[] = [];
    await inspectTree(directory, '', handles, files, snapshots, { entries: 0 });
    const found = new Set(files.map((file) => file.path));
    if (
      found.size !== files.length ||
      found.size !== inventory.size ||
      [...inventory.keys()].some((path) => !found.has(path))
    )
      throw new AdmissionError('inventory_mismatch');
    const videos = await probeFiles(files, inventory, originalLanguage, probes);
    if (videos.length === 0) throw new AdmissionError('invalid_media');
    await verifySnapshots([...snapshots, ...files]);
    return { state: 'accepted', videos };
  } catch (error) {
    // log: n/a — callers receive a closed categorical result, never paths or process stderr.
    return {
      state: 'rejected',
      reason: error instanceof AdmissionError ? error.reason : 'unsafe_file',
    };
  } finally {
    await Promise.all(handles.map((handle) => handle.close()));
  }
}

/** Production process boundary: both probes use ADR-0028's kind-specific localInputArgs. */
export function createSourceAdmission(
  ffprobePath: string,
): (
  root: string,
  manifest: readonly SourceFile[],
  originalLanguage: string | null,
) => Promise<SourceAdmission> {
  const probes = {
    video: createFfprobe(ffprobePath),
    subtitle: createFfprobe(ffprobePath, 'subtitle'),
  };
  return (root, manifest, originalLanguage) =>
    admitSource(root, manifest, originalLanguage, probes);
}
