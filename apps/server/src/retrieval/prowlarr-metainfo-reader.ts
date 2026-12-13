import { discoveryOrigin } from '../discover/discovery-http.js';
import { canonicalProwlarrMetainfoPath } from '../discover/prowlarr-metainfo-path.js';
import type { SourceCandidate } from '../discover/source-search.js';
import type { SourceSearchRepository } from '../discover/source-search-repository.js';
import type { MetainfoSelection, SelectedMetainfoReader } from './source-preparation.js';

export interface ProwlarrMetainfoSelection extends MetainfoSelection {
  readonly metainfoPath: string;
}

/** Trusted native observation of the exact proxy and its independently qualified source/VPN limits.
 * Neither discovery configuration, browser input nor HTTP headers may construct this authority.
 */
export interface QualifiedProwlarrSource {
  readonly origin: string;
  readonly sourceId: string;
  readonly metainfoPath: string;
  readonly containerId: string;
  readonly imageId: string;
  readonly networkNamespace: string;
  readonly policyFingerprint: string;
  readonly maximumMetainfoBytes: number;
  readonly maximumBytesPerSecond: number;
  readonly observedAtMs: number;
}

/** Real bounded proxy reader; qualified native observation remains a mandatory runtime port. */
export function createProwlarrMetainfoReader(options: {
  readonly origin: string;
  readonly apiKey: string;
  readonly apiKeyExpiresAtMs: number;
  readonly metadataRateBytesPerSecond: number;
  readonly repository: Pick<SourceSearchRepository, 'candidates'>;
  readonly fetch: typeof globalThis.fetch;
  readonly observe: (
    selection: ProwlarrMetainfoSelection,
    signal: AbortSignal,
  ) => Promise<QualifiedProwlarrSource | undefined>;
  readonly now?: () => number;
}): SelectedMetainfoReader {
  const origin = discoveryOrigin(options.origin);
  const now = options.now ?? Date.now;
  const maximum = 2 * 1024 * 1024;
  const apiKey = options.apiKey;
  const expiry = options.apiKeyExpiresAtMs;
  const rate = options.metadataRateBytesPerSecond;
  if (
    !/^[a-fA-F0-9]{32}$/.test(apiKey) ||
    !Number.isSafeInteger(expiry) ||
    expiry <= now() ||
    !Number.isSafeInteger(rate) ||
    rate < 1 ||
    rate > 2_147_483_647
  )
    throw new RangeError('Invalid private metainfo configuration');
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
    if (found.length !== 1 || typeof found[0]?.metainfoPath !== 'string') return undefined;
    const path = found[0].metainfoPath;
    return canonicalProwlarrMetainfoPath(path, selection.indexerId) === path ? path : undefined;
  }

  function qualified(
    proof: QualifiedProwlarrSource | undefined,
    selection: ProwlarrMetainfoSelection,
  ): proof is QualifiedProwlarrSource {
    const stamp = now();
    return (
      proof !== undefined &&
      proof.origin === origin &&
      proof.sourceId === selection.sourceId &&
      proof.metainfoPath === selection.metainfoPath &&
      /^[a-f0-9]{64}$/.test(proof.containerId) &&
      /^sha256:[a-f0-9]{64}$/.test(proof.imageId) &&
      /^net:\[[1-9][0-9]{0,19}\]$/.test(proof.networkNamespace) &&
      /^[a-f0-9]{64}$/.test(proof.policyFingerprint) &&
      proof.maximumMetainfoBytes === maximum &&
      proof.maximumBytesPerSecond === rate &&
      Number.isSafeInteger(proof.observedAtMs) &&
      proof.observedAtMs >= 0 &&
      proof.observedAtMs <= stamp &&
      stamp - proof.observedAtMs <= 5000
    );
  }

  const read: SelectedMetainfoReader = async (input, canFetch, caller) => {
    if (active) return undefined;
    const selection = Object.freeze({ ...input });
    if (
      selection.sourceId !== `prowlarr:${selection.indexerId}:${selection.reference}` ||
      !/^[a-f0-9]{40}$/.test(selection.reference)
    )
      return undefined;
    const path = locator(selection);
    if (!path) return undefined;
    const selected = Object.freeze({ ...selection, metainfoPath: path });
    const current = () =>
      !caller.aborted && now() < expiry && canFetch() && locator(selected) === path;
    const signal = AbortSignal.timeout(20_000);
    active = true;
    try {
      if (!current()) return undefined;
      const initial = await options.observe(selected, signal);
      const before = initial === undefined ? undefined : Object.freeze({ ...initial });
      if (!qualified(before, selected) || !current() || signal.aborted) return undefined;
      // Caller cancellation cannot settle dispatched private work before fetch/body cleanup.
      const response = await options.fetch(origin + path, {
        method: 'GET',
        redirect: 'error',
        signal,
        headers: {
          'X-Api-Key': apiKey,
          accept: 'application/x-bittorrent',
          'Accept-Encoding': 'identity',
        },
      });
      const mediaType = response.headers.get('content-type')?.split(';')[0]?.trim().toLowerCase();
      const declared = response.headers.get('content-length');
      if (
        !response.ok ||
        response.status !== 200 ||
        !response.body ||
        !current() ||
        signal.aborted ||
        !['application/x-bittorrent', 'application/octet-stream'].includes(mediaType ?? '') ||
        (response.headers.get('content-encoding') ?? 'identity').toLowerCase() !== 'identity' ||
        (declared !== null && (!/^[1-9][0-9]*$/.test(declared) || Number(declared) > maximum))
      ) {
        await response.body?.cancel();
        return undefined;
      }
      const reader = response.body.getReader();
      let total = 0;
      const chunks: Buffer[] = [];
      try {
        for (;;) {
          if (!current() || signal.aborted) return undefined;
          const part = await reader.read();
          if (part.done) break;
          total += part.value.byteLength;
          if (total > maximum || chunks.length >= 4096) return undefined;
          chunks.push(Buffer.from(part.value));
        }
      } finally {
        try {
          await reader.cancel();
        } finally {
          reader.releaseLock();
        }
      }
      if (
        !total ||
        (declared !== null && Number(declared) !== total) ||
        !current() ||
        signal.aborted
      )
        return undefined;
      const final = await options.observe(selected, signal);
      const after = final === undefined ? undefined : Object.freeze({ ...final });
      if (
        !qualified(after, selected) ||
        !current() ||
        signal.aborted ||
        after.observedAtMs < before.observedAtMs ||
        (['containerId', 'imageId', 'networkNamespace', 'policyFingerprint'] as const).some(
          (key) => before[key] !== after[key],
        )
      )
        return undefined;
      return new Uint8Array(Buffer.concat(chunks));
    } catch {
      // log: n/a — source preparation logs only its categorical result; URLs and credentials stay private.
      return undefined;
    } finally {
      active = false;
    }
  };
  return Object.assign(read, {
    supports: (candidate: SourceCandidate) =>
      typeof candidate.metainfoPath === 'string' &&
      canonicalProwlarrMetainfoPath(candidate.metainfoPath, candidate.indexerId) ===
        candidate.metainfoPath,
  });
}
