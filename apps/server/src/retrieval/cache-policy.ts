/** Physical allocation and available space, sampled on the cache's own volume. */
export interface CacheSpace {
  readonly volumeBytes: number;
  readonly availableBytes: number;
  readonly cacheBytes: number;
}

/** Durable cache metadata; higher priority numbers mean more urgent work. */
export interface CacheEntry {
  readonly id: string;
  /** Reclaimable physical allocation; never the preallocated logical file length. */
  readonly bytes: number;
  readonly lastOpenedAt: number;
  readonly lastPlayedAt: number | null;
  readonly activeReaders: number;
  readonly favouriteBytes: number;
  readonly priority: number;
}

/** Why a cache allocation is wanted; favourites outrank playback, which outranks prefetch. */
export type CacheKind = 'prefetch' | 'playback' | 'favourite';

/** Additional promised allocation, excluding bytes already committed to this entry. */
export interface CacheReservation {
  readonly entryId: string;
  readonly bytes: number;
  readonly kind: CacheKind;
  readonly priority: number;
  /** Growth only: the whole reservation once granted, which must fit the ceiling alone. */
  readonly totalBytes?: number;
}

/** One action only: a coordinator must remeasure space after every physical eviction. */
export type CacheDecision =
  | { readonly state: 'reserve'; readonly ceilingBytes: number }
  | {
      readonly state: 'evict';
      readonly entryId: string;
      readonly reason: 'unplayed_prefetch' | 'idle_playback';
    }
  | {
      readonly state: 'pressure';
      readonly action: 'refuse_preparation' | 'release_played_or_pause';
    };

/** Owner-adjustable default from ADR-0044; the measured-volume ceiling may be smaller. */
export const DEFAULT_CACHE_LIMIT_BYTES = 100 * 1024 ** 3;
/** #328 and ADR-0048: at least 2 GiB of the volume always stays free, whatever its size. */
export const MIN_FREE_RESERVE_BYTES = 2 * 1024 ** 3;
const RECENT_SHEET_MS = 5 * 60 * 1000;

function natural(value: number): void {
  if (!Number.isSafeInteger(value) || value < 0) throw new RangeError('Invalid cache quantity');
}

/**
 * ADR-0044 and ADR-0048: cache usage is already deducted from free space. The reserve is
 * max(15% of the volume, 2 GiB), the same rule the quota inspection sizes the project
 * with; the 15% share rounds upward, so integer arithmetic never borrows even one byte.
 */
export function cacheCeiling(space: CacheSpace, ownerLimit = DEFAULT_CACHE_LIMIT_BYTES): number {
  for (const value of [space.volumeBytes, space.availableBytes, space.cacheBytes, ownerLimit])
    natural(value);
  const volume = BigInt(space.volumeBytes);
  const available = BigInt(space.availableBytes);
  const cached = BigInt(space.cacheBytes);
  if (volume === 0n || available + cached > volume) throw new RangeError('Invalid cache volume');
  const share = (volume * 15n + 99n) / 100n;
  const floor = BigInt(MIN_FREE_RESERVE_BYTES);
  const reserve = share > floor ? share : floor;
  const capacity = cached + available - reserve;
  if (capacity < 0n) return 0;
  return Number(capacity < BigInt(ownerLimit) ? capacity : BigInt(ownerLimit));
}

function validateEntries(entries: readonly CacheEntry[]): void {
  const ids = new Set<string>();
  for (const entry of entries) {
    if (typeof entry.id !== 'string' || !entry.id || ids.has(entry.id))
      throw new RangeError('Invalid cache identity');
    ids.add(entry.id);
    for (const value of [
      entry.bytes,
      entry.lastOpenedAt,
      entry.activeReaders,
      entry.favouriteBytes,
      entry.priority,
    ])
      natural(value);
    if (entry.lastPlayedAt !== null) natural(entry.lastPlayedAt);
    // A stamp after `now` means the clock stepped back: it reads as "just now", never as
    // corruption, so a clock step cannot block every later decision.
    if (entry.favouriteBytes > entry.bytes) throw new RangeError('Invalid cache metadata');
  }
}

/**
 * REQ-53 pressure policy, without filesystem effects or a playback authorization.
 * `committedBytes` includes existing allocation and outstanding promises. The caller
 * must hold its reservation lock while sampling the cache volume and applying an action,
 * and supply owned cache generations only, never permanent library entries.
 * Active readers and favourite-bearing entries cannot be deleted whole. Sliding-window
 * release is delegated to the verified reader; a pressure result never permits growth.
 */
export function decideCacheReservation(
  space: CacheSpace,
  committedBytes: number,
  entries: readonly CacheEntry[],
  request: CacheReservation,
  now: number,
  ownerLimit = DEFAULT_CACHE_LIMIT_BYTES,
): CacheDecision {
  natural(committedBytes);
  natural(request.bytes);
  natural(request.priority);
  if (request.totalBytes !== undefined) natural(request.totalBytes);
  natural(now);
  if (
    typeof request.entryId !== 'string' ||
    !request.entryId ||
    !['prefetch', 'playback', 'favourite'].includes(request.kind)
  )
    throw new RangeError('Invalid cache request');
  const ceilingBytes = cacheCeiling(space, ownerLimit);
  if (committedBytes < space.cacheBytes) throw new RangeError('Unaccounted cache allocation');
  validateEntries(entries);
  if (BigInt(committedBytes) + BigInt(request.bytes) <= BigInt(ceilingBytes))
    return { state: 'reserve', ceilingBytes };

  const pressure: CacheDecision = {
    state: 'pressure',
    action: request.kind === 'playback' ? 'release_played_or_pause' : 'refuse_preparation',
  };
  // Evicting cache allocation moves the same bytes into free space: it cannot raise
  // this ceiling. Do not delete anything for a request that could never fit alone.
  if (Math.max(request.bytes, request.totalBytes ?? 0) > ceilingBytes) return pressure;

  const candidates = entries.filter(
    (entry) =>
      entry.id !== request.entryId &&
      entry.bytes > 0 &&
      entry.activeReaders === 0 &&
      entry.favouriteBytes === 0 &&
      !(
        request.kind === 'prefetch' &&
        entry.lastPlayedAt === null &&
        entry.priority >= request.priority &&
        now - entry.lastOpenedAt < RECENT_SHEET_MS
      ),
  );
  candidates.sort((a, b) => {
    const tier = Number(a.lastPlayedAt !== null) - Number(b.lastPlayedAt !== null);
    const time = (a.lastPlayedAt ?? a.lastOpenedAt) - (b.lastPlayedAt ?? b.lastOpenedAt);
    if (tier || time) return tier || time;
    if (a.id === b.id) return 0;
    return a.id < b.id ? -1 : 1;
  });
  const oldest = candidates[0];
  if (oldest)
    return {
      state: 'evict',
      entryId: oldest.id,
      reason: oldest.lastPlayedAt === null ? 'unplayed_prefetch' : 'idle_playback',
    };
  return pressure;
}
