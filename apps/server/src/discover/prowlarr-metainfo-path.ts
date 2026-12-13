import { hasControlChar } from '../library/path-guard.js';
import { discoveryOrigin } from './discovery-http.js';

/** Fixed private proxy route only; the upstream protected token is opaque and never decoded here. */
export function canonicalProwlarrMetainfoPath(path: string, indexerId: number): string | undefined {
  if (
    !Number.isSafeInteger(indexerId) ||
    indexerId < 1 ||
    indexerId > 2_147_483_647 ||
    path.length > 12_288 ||
    !path.startsWith('/') ||
    path.startsWith('//')
  )
    return undefined;
  const parsed = URL.parse(path, 'http://127.0.0.1');
  if (
    !parsed ||
    parsed.origin !== 'http://127.0.0.1' ||
    parsed.hash ||
    ![`/${indexerId}/download`, `/api/v1/indexer/${indexerId}/download`].includes(parsed.pathname)
  )
    return undefined;
  if (
    [...parsed.searchParams.keys()].some((key) => key !== 'link' && key !== 'file') ||
    parsed.searchParams.getAll('link').length !== 1 ||
    parsed.searchParams.getAll('file').length !== 1
  )
    return undefined;
  const link = parsed.searchParams.get('link') ?? '';
  const file = parsed.searchParams.get('file') ?? '';
  if (
    !/^[a-zA-Z0-9_-]{1,8192}$/.test(link) ||
    !file ||
    Buffer.byteLength(file) > 1024 ||
    hasControlChar(file)
  )
    return undefined;
  return `/${indexerId}/download?${new URLSearchParams({ link, file })}`;
}

/** Capture only this configured Prowlarr origin; no API credential survives persistence. */
export function captureProwlarrMetainfoPath(
  value: string,
  indexerId: number,
  origin: string,
  apiKey: string,
): string | undefined {
  const fixed = discoveryOrigin(origin);
  if (value.length > 12_288) return undefined;
  const parsed = URL.parse(value);
  if (!parsed || parsed.origin !== fixed || parsed.username || parsed.password || parsed.hash)
    return undefined;
  const credentials = parsed.searchParams.getAll('apikey');
  if (credentials.length > 1 || (credentials.length === 1 && credentials[0] !== apiKey))
    return undefined;
  parsed.searchParams.delete('apikey');
  return canonicalProwlarrMetainfoPath(parsed.pathname + parsed.search, indexerId);
}
