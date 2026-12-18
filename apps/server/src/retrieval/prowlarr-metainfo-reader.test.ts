import { expect, it, vi } from 'vitest';
import { createProwlarrMetainfoReader } from './prowlarr-metainfo-reader.js';
import type { NativeSearchTransport } from './native-search-transport.js';
import type { MetainfoSelection } from './source-preparation.js';
import type { SourceCandidate } from '../discover/source-search.js';

const LOCATOR = '0123456789abcdef0123456789abcdef';
const OTHER_LOCATOR = 'fedcba9876543210fedcba9876543210';
const bytes = new Uint8Array(Buffer.from('unadmitted torrent bytes'));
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
const candidate = (fields: Partial<SourceCandidate> = {}): SourceCandidate => ({
  reference: selection.reference,
  indexerId: selection.indexerId,
  expectedBytes: selection.expectedBytes,
  seeders: selection.seeders,
  originalLanguage: selection.originalLanguage,
  metainfoPath: LOCATOR,
  ...fields,
});
const live = () => new AbortController().signal;

function fixture(
  options: { admit?: (value: MetainfoSelection) => boolean; timeoutMs?: number } = {},
) {
  let candidates: unknown = [candidate()];
  const readMetainfo = vi.fn<NativeSearchTransport['readMetainfo']>(async () => bytes);
  const repository = { candidates: vi.fn(() => candidates as readonly SourceCandidate[]) };
  const read = createProwlarrMetainfoReader({
    transport: { readMetainfo },
    repository,
    ...options,
  });
  return {
    read,
    readMetainfo,
    repository,
    candidates: (value: unknown) => {
      candidates = value;
    },
  };
}

it('reads the torrent body through the locator the persisted candidate carries', async () => {
  const h = fixture();
  expect(await h.read(selection, () => true, live())).toEqual(bytes);
  expect(h.repository.candidates).toHaveBeenCalledWith(603);
  expect(h.readMetainfo).toHaveBeenCalledExactlyOnceWith(LOCATOR, expect.any(AbortSignal));
});

it.each([
  ['a foreign source id', { sourceId: 'prowlarr:2:' + 'a'.repeat(40) }],
  ['a source id of another reference', { sourceId: 'prowlarr:1:' + 'b'.repeat(40) }],
  [
    'an upper-case reference',
    { reference: 'A'.repeat(40), sourceId: 'prowlarr:1:' + 'A'.repeat(40) },
  ],
  ['a short reference', { reference: 'a'.repeat(39), sourceId: 'prowlarr:1:' + 'a'.repeat(39) }],
])('refuses %s before any lookup or IO', async (_name, change) => {
  const h = fixture();
  expect(await h.read({ ...selection, ...change }, () => true, live())).toBeUndefined();
  expect(h.repository.candidates).not.toHaveBeenCalled();
  expect(h.readMetainfo).not.toHaveBeenCalled();
});

it('re-runs the operator admission on every read with an immutable selection', async () => {
  let allowed = true;
  const admit = vi.fn((value: MetainfoSelection) => {
    expect(Object.isFrozen(value)).toBe(true);
    return allowed;
  });
  const h = fixture({ admit });
  expect(await h.read(selection, () => true, live())).toEqual(bytes);
  allowed = false;
  expect(await h.read(selection, () => true, live())).toBeUndefined();
  expect(admit).toHaveBeenCalledTimes(2);
  expect(admit).toHaveBeenCalledWith(selection);
  expect(h.readMetainfo).toHaveBeenCalledTimes(1);
});

it.each([
  ['another reference', [candidate({ reference: 'b'.repeat(40) })]],
  ['another indexer', [candidate({ indexerId: 2 })]],
  ['another size', [candidate({ expectedBytes: 101 })]],
  ['no locator', [candidate({ metainfoPath: undefined })]],
  ['a legacy proxy path', [candidate({ metainfoPath: '/1/download?link=opaque&file=movie' })]],
  ['an upper-case locator', [candidate({ metainfoPath: LOCATOR.toUpperCase() })]],
  ['a short locator', [candidate({ metainfoPath: LOCATOR.slice(1) })]],
  ['no candidate', []],
  ['two matching candidates', [candidate(), candidate({ metainfoPath: OTHER_LOCATOR })]],
  ['a non-array answer', {}],
  [
    'an oversized list',
    Array.from({ length: 101 }, () => candidate({ reference: 'c'.repeat(40) })),
  ],
])('performs no IO for %s', async (_name, candidates) => {
  const h = fixture();
  h.candidates(candidates);
  expect(await h.read(selection, () => true, live())).toBeUndefined();
  expect(h.readMetainfo).not.toHaveBeenCalled();
});

it('selects the one matching candidate among unrelated ones', async () => {
  const h = fixture();
  h.candidates([
    candidate({ reference: 'b'.repeat(40), metainfoPath: OTHER_LOCATOR }),
    candidate(),
  ]);
  expect(await h.read(selection, () => true, live())).toEqual(bytes);
  expect(h.readMetainfo).toHaveBeenCalledWith(LOCATOR, expect.any(AbortSignal));
});

it('performs no IO when dispatch is already withdrawn or the caller already cancelled', async () => {
  const h = fixture();
  expect(await h.read(selection, () => false, live())).toBeUndefined();
  const abort = new AbortController();
  abort.abort();
  expect(await h.read(selection, () => true, abort.signal)).toBeUndefined();
  expect(h.readMetainfo).not.toHaveBeenCalled();
});

it('discards the body when dispatch is withdrawn during the read', async () => {
  const h = fixture();
  let allowed = true;
  h.readMetainfo.mockImplementation(async () => {
    allowed = false;
    return bytes;
  });
  expect(await h.read(selection, () => allowed, live())).toBeUndefined();
});

it('discards the body when the caller cancels during the read', async () => {
  const h = fixture();
  const abort = new AbortController();
  h.readMetainfo.mockImplementation(async () => {
    abort.abort();
    return bytes;
  });
  expect(await h.read(selection, () => true, abort.signal)).toBeUndefined();
});

it('never revives a locator that changed during the read', async () => {
  const h = fixture();
  h.readMetainfo.mockImplementation(async () => {
    h.candidates([candidate({ metainfoPath: OTHER_LOCATOR })]);
    return bytes;
  });
  expect(await h.read(selection, () => true, live())).toBeUndefined();
});

it('never revives a candidate that disappeared during the read', async () => {
  const h = fixture();
  h.readMetainfo.mockImplementation(async () => {
    h.candidates([]);
    return bytes;
  });
  expect(await h.read(selection, () => true, live())).toBeUndefined();
});

it.each([
  ['locator_unknown', async () => 'locator_unknown' as const],
  ['an unavailable engine', async () => undefined],
  [
    'a transport failure',
    async () => Promise.reject(new Error('Private native control unconfirmed')),
  ],
  ['a malformed answer', async () => 'text' as unknown as Uint8Array],
])('answers undefined for %s', async (_name, answer) => {
  const h = fixture();
  h.readMetainfo.mockImplementation(answer);
  expect(await h.read(selection, () => true, live())).toBeUndefined();
});

it('allows one read at a time and frees the slot after success and after failure', async () => {
  const h = fixture();
  let finish: (value: Uint8Array) => void = () => undefined;
  h.readMetainfo.mockImplementationOnce(
    () =>
      new Promise<Uint8Array>((resolve) => {
        finish = resolve;
      }),
  );
  const pending = h.read(selection, () => true, live());
  await vi.waitFor(() => expect(h.readMetainfo).toHaveBeenCalledTimes(1));
  expect(await h.read(selection, () => true, live())).toBeUndefined();
  expect(h.readMetainfo).toHaveBeenCalledTimes(1);
  finish(bytes);
  expect(await pending).toEqual(bytes);
  h.readMetainfo.mockRejectedValueOnce(new Error('synthetic failure'));
  expect(await h.read(selection, () => true, live())).toBeUndefined();
  expect(await h.read(selection, () => true, live())).toEqual(bytes);
});

it('bounds the read with its own deadline', async () => {
  const h = fixture({ timeoutMs: 20 });
  h.readMetainfo.mockImplementation(
    (_locator, signal) =>
      new Promise<Uint8Array>((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(signal.reason), { once: true });
      }),
  );
  expect(await h.read(selection, () => true, live())).toBeUndefined();
  expect(h.readMetainfo).toHaveBeenCalledTimes(1);
});

it('supports exactly the candidates that carry an engine locator', () => {
  const { supports } = fixture().read;
  if (!supports) throw new Error('The reader must declare its supported candidates');
  expect(supports(candidate())).toBe(true);
  expect(supports(candidate({ metainfoPath: undefined }))).toBe(false);
  expect(supports(candidate({ metainfoPath: '/1/download?link=a&file=b' }))).toBe(false);
  expect(supports(candidate({ metainfoPath: LOCATOR + '0' }))).toBe(false);
});
