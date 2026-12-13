import { expect, it, vi } from 'vitest';
import { createProwlarrMetainfoReader } from './prowlarr-metainfo-reader.js';
import type { QualifiedProwlarrSource } from './prowlarr-metainfo-reader.js';
import type { MetainfoSelection } from './source-preparation.js';
import type { SourceCandidate } from '../discover/source-search.js';

const origin = 'http://127.0.0.1:19696';
const path = '/1/download?link=opaque_token&file=movie';
const bytes = Buffer.from('unadmitted torrent bytes');
const selection: MetainfoSelection = {
  targetId: '11111111-1111-4111-8111-111111111111',
  tmdbId: 603,
  indexerId: 1,
  reference: 'a'.repeat(40),
  sourceId: 'prowlarr:1:' + 'a'.repeat(40),
  expectedBytes: 100,
  seeders: 10,
  originalLanguage: 'fr',
};

function fixture() {
  let now = 1_000_000;
  let candidates: readonly SourceCandidate[] = [{ ...selection, metainfoPath: path }];
  const repository = { candidates: vi.fn(() => candidates) };
  const proof: QualifiedProwlarrSource = {
    origin,
    sourceId: selection.sourceId,
    metainfoPath: path,
    containerId: 'c'.repeat(64),
    imageId: 'sha256:' + 'd'.repeat(64),
    networkNamespace: 'net:[1234]',
    policyFingerprint: 'e'.repeat(64),
    maximumMetainfoBytes: 2 * 1024 * 1024,
    maximumBytesPerSecond: 100_000,
    observedAtMs: now,
  };
  const observe = vi.fn(
    async () => ({ ...proof, observedAtMs: now }) as QualifiedProwlarrSource | undefined,
  );
  const fetch = vi.fn<typeof globalThis.fetch>(
    async () =>
      new Response(bytes, {
        headers: {
          'content-type': 'application/x-bittorrent',
          'content-length': String(bytes.length),
        },
      }),
  );
  const read = createProwlarrMetainfoReader({
    origin,
    apiKey: 'b'.repeat(32),
    apiKeyExpiresAtMs: now + 60_000,
    metadataRateBytesPerSecond: 100_000,
    repository,
    observe,
    fetch,
    now: () => now,
  });
  return {
    proof,
    read,
    observe,
    fetch,
    repository,
    advance: (delta: number) => {
      now += delta;
    },
    candidates: (value: readonly SourceCandidate[]) => {
      candidates = value;
    },
  };
}

it('uses the exact persisted path, header-only key and independent qualified observation around actual bytes', async () => {
  const h = fixture();
  const result = await h.read(selection, () => true, new AbortController().signal);
  expect(Buffer.from(result ?? [])).toEqual(bytes);
  expect(h.observe).toHaveBeenCalledTimes(2);
  expect(h.fetch).toHaveBeenCalledWith(
    origin + path,
    expect.objectContaining({
      method: 'GET',
      redirect: 'error',
      signal: expect.any(AbortSignal),
      headers: {
        'X-Api-Key': 'b'.repeat(32),
        accept: 'application/x-bittorrent',
        'Accept-Encoding': 'identity',
      },
    }),
  );
});

it.each(['missing', 'stale', 'origin', 'source', 'namespace', 'budget'] as const)(
  'refuses %s authority before HTTP',
  async (kind) => {
    const h = fixture();
    const proof = { ...h.proof };
    if (kind === 'stale') proof.observedAtMs -= 5001;
    if (kind === 'origin') proof.origin = 'http://127.0.0.1:1';
    if (kind === 'source') proof.sourceId = 'different';
    if (kind === 'namespace') proof.networkNamespace = 'wrong';
    if (kind === 'budget') proof.maximumBytesPerSecond += 1;
    h.observe.mockResolvedValue(kind === 'missing' ? undefined : proof);
    expect(await h.read(selection, () => true, new AbortController().signal)).toBeUndefined();
    expect(h.fetch).not.toHaveBeenCalled();
  },
);

it('rechecks source freshness and dispatch permission after awaited native observation', async () => {
  const h = fixture();
  let allowed = true;
  h.observe.mockImplementation(async () => {
    allowed = false;
    return h.proof;
  });
  expect(await h.read(selection, () => allowed, new AbortController().signal)).toBeUndefined();
  expect(h.fetch).not.toHaveBeenCalled();
});

it('rejects a changed proxy instance after IO', async () => {
  const h = fixture();
  h.observe
    .mockResolvedValueOnce(h.proof)
    .mockResolvedValueOnce({ ...h.proof, containerId: 'f'.repeat(64) });
  expect(await h.read(selection, () => true, new AbortController().signal)).toBeUndefined();
});

it('never revives a changed locator or expired key after IO', async () => {
  const h = fixture();
  h.fetch.mockImplementation(async () => {
    h.candidates([{ ...selection, metainfoPath: '/1/download?link=different&file=movie' }]);
    return new Response(bytes, { headers: { 'content-type': 'application/x-bittorrent' } });
  });
  expect(await h.read(selection, () => true, new AbortController().signal)).toBeUndefined();
  const expired = fixture();
  expired.advance(60_000);
  expect(await expired.read(selection, () => true, new AbortController().signal)).toBeUndefined();
  expect(expired.fetch).not.toHaveBeenCalled();
});

it.each(['redirect', 'magnet', 'encoding', 'large', 'truncated', 'empty'] as const)(
  'refuses %s responses',
  async (kind) => {
    const h = fixture();
    const response =
      kind === 'redirect'
        ? new Response(null, { status: 301, headers: { location: 'magnet:?xt=private' } })
        : new Response(
            kind === 'large' ? Buffer.alloc(2 * 1024 * 1024 + 1) : kind === 'empty' ? '' : bytes,
            {
              headers: {
                'content-type': kind === 'magnet' ? 'text/plain' : 'application/x-bittorrent',
                ...(kind === 'encoding' ? { 'content-encoding': 'gzip' } : {}),
                ...(kind === 'truncated' ? { 'content-length': '1000' } : {}),
              },
            },
          );
    h.fetch.mockResolvedValue(response);
    expect(await h.read(selection, () => true, new AbortController().signal)).toBeUndefined();
  },
);

it('retains the occupied reader through cancelled uncooperative HTTP and actual body cleanup', async () => {
  const h = fixture();
  let release: (response: Response) => void = () => undefined;
  h.fetch.mockImplementation(
    () =>
      new Promise<Response>((resolve) => {
        release = resolve;
      }),
  );
  const abort = new AbortController();
  const pending = h.read(selection, () => true, abort.signal);
  await vi.waitFor(() => expect(h.fetch).toHaveBeenCalledTimes(1));
  abort.abort();
  expect(await h.read(selection, () => true, new AbortController().signal)).toBeUndefined();
  let finish: () => void = () => undefined;
  const cancel = vi.fn(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  release(
    new Response(new ReadableStream<Uint8Array>({ cancel }), {
      headers: { 'content-type': 'application/x-bittorrent' },
    }),
  );
  await vi.waitFor(() => expect(cancel).toHaveBeenCalledTimes(1));
  expect(await h.read(selection, () => true, new AbortController().signal)).toBeUndefined();
  expect(h.fetch).toHaveBeenCalledTimes(1);
  finish();
  expect(await pending).toBeUndefined();
});

it('requires a single supported private locator and performs no IO for pre-cancellation', async () => {
  const h = fixture();
  const abort = new AbortController();
  abort.abort();
  expect(await h.read(selection, () => true, abort.signal)).toBeUndefined();
  h.candidates([{ ...selection }]);
  expect(await h.read(selection, () => true, new AbortController().signal)).toBeUndefined();
  h.candidates([
    { ...selection, metainfoPath: path },
    { ...selection, metainfoPath: path },
  ]);
  expect(await h.read(selection, () => true, new AbortController().signal)).toBeUndefined();
  expect(h.fetch).not.toHaveBeenCalled();
  expect(h.observe).not.toHaveBeenCalled();
});

it('captures independent scalar proof values before HTTP can mutate a reused observation object', async () => {
  const h = fixture();
  const shared = { ...h.proof };
  h.observe.mockImplementation(async () => shared);
  h.fetch.mockImplementation(async () => {
    shared.containerId = 'f'.repeat(64);
    return new Response(bytes, { headers: { 'content-type': 'application/x-bittorrent' } });
  });
  expect(await h.read(selection, () => true, new AbortController().signal)).toBeUndefined();
});
