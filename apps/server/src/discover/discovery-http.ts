const MAX_BYTES = 2 * 1024 * 1024;

/** Categorical error only: never carries a URL, API key or upstream response/cause. */
export class DiscoveryUpstreamError extends Error {
  constructor(readonly retryAfterMs: number = 300_000) {
    super('discovery upstream unavailable');
  }
}

/** Accept delta seconds or HTTP date, conservatively bounded between one minute and 30 days. */
function retryDelay(value: string | null): number {
  if (!value) return 5 * 60_000;
  const seconds = /^\d+$/.test(value) ? Number(value) : NaN;
  const ms = Number.isFinite(seconds) ? seconds * 1000 : Date.parse(value) - Date.now();
  return Number.isFinite(ms)
    ? Math.min(30 * 24 * 60 * 60_000, Math.max(60_000, Math.ceil(ms)))
    : 5 * 60_000;
}

/** Validates a fixed local destination; no credentials, paths, redirects or proxy URL input. */
export function discoveryOrigin(value: string): string {
  const url = URL.parse(value);
  if (
    !url ||
    url.protocol !== 'http:' ||
    url.hostname !== '127.0.0.1' ||
    url.username ||
    url.password ||
    url.pathname !== '/' ||
    url.search ||
    url.hash
  )
    throw new Error('Discovery URL must be an http loopback origin');
  return url.origin;
}

/** A fixed loopback read boundary shared by local discovery adapters. */
export interface DiscoveryHttpOptions {
  readonly origin: string;
  readonly apiKey: string;
  readonly fetch: typeof globalThis.fetch;
  readonly apiVersion: 'v1' | 'v3';
}

/** Bounded authenticated GETs; redirects and raw transport/parser diagnostics are refused. */
export function createDiscoveryReader(options: DiscoveryHttpOptions) {
  const origin = discoveryOrigin(options.origin);
  if (!/^[a-fA-F0-9]{32}$/.test(options.apiKey)) throw new Error('Invalid discovery API key');
  async function read(path: string, parent: AbortSignal): Promise<unknown> {
    const timeout = AbortSignal.timeout(10_000);
    const signal = AbortSignal.any([parent, timeout]);
    try {
      signal.throwIfAborted();
      const response = await options.fetch(`${origin}/api/${options.apiVersion}/${path}`, {
        method: 'GET',
        redirect: 'error',
        signal,
        headers: { 'X-Api-Key': options.apiKey, accept: 'application/json' },
      });
      if (!response.ok || !response.body) {
        await response.body?.cancel();
        throw new DiscoveryUpstreamError(retryDelay(response.headers.get('retry-after')));
      }
      if (signal.aborted) {
        await response.body.cancel();
        throw new DiscoveryUpstreamError();
      }
      const reader = response.body.getReader();
      let size = 0;
      const chunks: Uint8Array[] = [];
      let cancel: () => void = () => undefined;
      const aborted = new Promise<never>((_resolve, reject) => {
        cancel = () => reject(new DiscoveryUpstreamError());
        signal.addEventListener('abort', cancel, { once: true });
      });
      try {
        for (;;) {
          signal.throwIfAborted();
          const chunk = await Promise.race([reader.read(), aborted]);
          if (chunk.done) break;
          size += chunk.value.byteLength;
          if (size > MAX_BYTES || chunks.length >= 4096) throw new DiscoveryUpstreamError();
          chunks.push(chunk.value);
        }
      } finally {
        signal.removeEventListener('abort', cancel);
        await reader.cancel();
        reader.releaseLock();
      }
      return JSON.parse(Buffer.concat(chunks).toString('utf8')) as unknown;
    } catch (error) {
      // Replace even transport and parser errors, which may embed private upstream data.
      throw error instanceof DiscoveryUpstreamError ? error : new DiscoveryUpstreamError();
    }
  }

  return read;
}
