import { afterEach, expect, it, vi } from 'vitest';
import { createDiscoveryReader, discoveryOrigin } from './discovery-http.js';

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});
function setup() {
  const fetch = vi.fn<typeof globalThis.fetch>();
  const read = createDiscoveryReader({
    origin: 'http://127.0.0.1:19696',
    apiKey: 'a'.repeat(32),
    apiVersion: 'v1',
    fetch,
  });
  return { fetch, read: (signal = new AbortController().signal) => read('indexer', signal) };
}

it.each(['parent', 'timeout'] as const)(
  'cancels a stalled response body on %s abort',
  async (reason) => {
    const parent = new AbortController();
    const timeout = new AbortController();
    const timer = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(timeout.signal);
    const h = setup();
    const cancel = vi.fn();
    h.fetch.mockResolvedValue(
      new Response(
        new ReadableStream({
          start(controller) {
            controller.enqueue(new TextEncoder().encode('['));
          },
          cancel,
        }),
      ),
    );
    const operation = h.read(parent.signal);
    await vi.waitFor(() => expect(h.fetch).toHaveBeenCalledTimes(1));
    (reason === 'parent' ? parent : timeout).abort();
    await expect(operation).rejects.toThrow(/^discovery upstream unavailable$/);
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(timer).toHaveBeenCalledWith(10_000);
  },
);

it('passes in-flight parent cancellation through to a pending HTTP request', async () => {
  const h = setup();
  const parent = new AbortController();
  h.fetch.mockImplementation(
    async (_url, options) =>
      new Promise((_resolve, reject) => {
        options?.signal?.addEventListener('abort', () => reject(new Error('PRIVATE URL')), {
          once: true,
        });
      }),
  );
  const operation = h.read(parent.signal);
  await vi.waitFor(() => expect(h.fetch).toHaveBeenCalledTimes(1));
  parent.abort();
  await expect(operation).rejects.toThrow(/^discovery upstream unavailable$/);
});

it('bounds the number of stream chunks as well as their total bytes', async () => {
  const h = setup();
  const cancel = vi.fn();
  h.fetch.mockResolvedValue(
    new Response(
      new ReadableStream({
        pull(controller) {
          controller.enqueue(new Uint8Array([32]));
        },
        cancel,
      }),
    ),
  );
  await expect(h.read()).rejects.toThrow(/^discovery upstream unavailable$/);
  expect(cancel).toHaveBeenCalledTimes(1);
});

it.each([
  'https://127.0.0.1',
  'http://localhost',
  'http://192.168.1.2',
  'http://127.0.0.1/a',
  'http://user:secret@127.0.0.1',
  'http://127.0.0.1?key=secret',
  'http://127.0.0.1#fragment',
  'not a URL',
])('refuses unsafe origin %s', (origin) => {
  expect(() => discoveryOrigin(origin)).toThrow(/^Discovery URL must be an http loopback origin$/);
});
it('validates a key without echoing it', () => {
  expect(() =>
    createDiscoveryReader({
      origin: 'http://127.0.0.1',
      apiKey: 'PRIVATE',
      apiVersion: 'v1',
      fetch,
    }),
  ).toThrow(/^Invalid discovery API key$/);
});
it.each([401, 403, 429, 503])('sanitizes HTTP %s without retrying', async (status) => {
  const h = setup();
  h.fetch.mockResolvedValue(new Response('PRIVATE', { status }));
  await expect(h.read()).rejects.toThrow(/^discovery upstream unavailable$/);
  expect(h.fetch).toHaveBeenCalledTimes(1);
});
it.each([
  ['120', 120_000],
  ['Sun, 15 Nov 2026 12:02:00 GMT', 120_000],
  ['invalid PRIVATE', 300_000],
  ['0', 60_000],
  ['9999999999', 30 * 86_400_000],
])('bounds Retry-After %s', async (value, retryAfterMs) => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-11-15T12:00:00Z'));
  const h = setup();
  h.fetch.mockResolvedValue(new Response('', { status: 429, headers: { 'retry-after': value } }));
  await expect(h.read()).rejects.toMatchObject({ retryAfterMs });
});
it('contains transport, parser and oversized-stream errors and cancels the reader', async () => {
  const h = setup();
  h.fetch.mockRejectedValueOnce(new Error('PRIVATE URL AND KEY'));
  await expect(h.read()).rejects.toThrow(/^discovery upstream unavailable$/);
  h.fetch.mockResolvedValueOnce(new Response('not json PRIVATE'));
  await expect(h.read()).rejects.toThrow(/^discovery upstream unavailable$/);
  const cancel = vi.fn();
  h.fetch.mockResolvedValueOnce(
    new Response(
      new ReadableStream({
        start(controller) {
          controller.enqueue(new Uint8Array(2 * 1024 * 1024 + 1));
        },
        cancel,
      }),
    ),
  );
  await expect(h.read()).rejects.toThrow(/^discovery upstream unavailable$/);
  expect(cancel).toHaveBeenCalledTimes(1);
});
it('does not start IO after cancellation and passes an abort signal to the transport', async () => {
  const h = setup();
  const abort = new AbortController();
  abort.abort();
  await expect(h.read(abort.signal)).rejects.toThrow(/^discovery upstream unavailable$/);
  expect(h.fetch).not.toHaveBeenCalled();
  h.fetch.mockImplementation(async (_url, options) => {
    expect(options?.signal).toBeInstanceOf(AbortSignal);
    return Response.json([]);
  });
  expect(await h.read()).toEqual([]);
});
