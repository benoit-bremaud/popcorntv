import type { SourceCandidate } from '../discover/source-search.js';
import type { SourceSearchRepository } from '../discover/source-search-repository.js';
import { isSearchLocator, type NativeSearchTransport } from './native-search-transport.js';
import type { MetainfoSelection, SelectedMetainfoReader } from './source-preparation.js';

/** Torrent body through the engine relay (ADR-0049): the server holds a locator id, never a URL
 * or a key. The engine brackets the read with its own network observation and permit.
 */
export function createProwlarrMetainfoReader(options: {
  readonly transport: Pick<NativeSearchTransport, 'readMetainfo'>;
  readonly repository: Pick<SourceSearchRepository, 'candidates'>;
  /** Operator mapping checks (the archive pin) re-run on every read; cached discovery can predate them. */
  readonly admit?: (selection: MetainfoSelection) => boolean;
  readonly timeoutMs?: number;
}): SelectedMetainfoReader {
  const timeoutMs = options.timeoutMs ?? 30_000;
  let active = false;

  function locator(selection: MetainfoSelection): string | undefined {
    const candidates = options.repository.candidates(selection.tmdbId);
    if (!Array.isArray(candidates) || candidates.length > 100) return undefined;
    const found = candidates.filter(
      (candidate) =>
        candidate.reference === selection.reference &&
        candidate.indexerId === selection.indexerId &&
        candidate.expectedBytes === selection.expectedBytes,
    );
    const value = found.length === 1 ? found[0]?.metainfoPath : undefined;
    return isSearchLocator(value) ? value : undefined;
  }

  const read: SelectedMetainfoReader = async (input, canFetch, caller) => {
    if (active) return undefined;
    const selection = Object.freeze({ ...input });
    if (
      selection.sourceId !== `prowlarr:${selection.indexerId}:${selection.reference}` ||
      !/^[a-f0-9]{40}$/.test(selection.reference) ||
      (options.admit && !options.admit(selection))
    )
      return undefined;
    const id = locator(selection);
    if (!id) return undefined;
    const current = () => !caller.aborted && canFetch() && locator(selection) === id;
    active = true;
    try {
      if (!current()) return undefined;
      const data = await options.transport.readMetainfo(id, AbortSignal.timeout(timeoutMs));
      return data instanceof Uint8Array && current() ? data : undefined;
    } catch {
      // log: n/a — source preparation logs only its categorical result; locators stay private.
      return undefined;
    } finally {
      active = false;
    }
  };
  return Object.assign(read, {
    supports: (candidate: SourceCandidate) => isSearchLocator(candidate.metainfoPath),
  });
}
