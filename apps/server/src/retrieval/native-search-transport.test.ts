import { createHmac } from 'node:crypto';
import { chmod, mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:net';
import type { Socket } from 'node:net';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import {
  canonicalJson,
  createNativeSearchTransport,
  isSearchLocator,
} from './native-search-transport.js';

const key = Buffer.from(Array.from({ length: 32 }, (_, i) => i));
const now = 1_800_000_000_000;
const LOCATOR = '0123456789abcdef0123456789abcdef';
const MAX_METAINFO = 2 * 1024 * 1024;
const signal = () => new AbortController().signal;
const cleanup: Array<() => Promise<void>> = [];
afterEach(async () => {
  for (const close of cleanup.splice(0)) await close();
});

interface Received {
  readonly raw: string;
  readonly value: Record<string, unknown> & {
    readonly requestId: string;
    readonly operation: string;
  };
}
interface Reply {
  /** Fields merged over the correct `requestId` and `version`; an `undefined` field is omitted.
   * Without a `kind` the operation's normal answer is the base; with one, nothing else is added. */
  readonly value?: Record<string, unknown>;
  /** A body sent as is, with a valid MAC over it. */
  readonly body?: Buffer;
  readonly corruptMac?: boolean;
  readonly trailing?: boolean;
  readonly declaredLength?: number;
}

const release = {
  indexerId: 7,
  protocol: 'torrent',
  guid: 'https://archive.org/details/film',
  infoHash: 'A'.repeat(40),
  infoUrl: null,
  size: 1000,
  seeders: 4,
  imdbId: 63350,
  tmdbId: 10331,
  categories: [{ id: 2000 }],
};
const indexers = {
  kind: 'indexers',
  indexers: [{ id: 7, enable: true, protocol: 'torrent' }],
  statuses: [{ indexerId: 7, disabledTill: null }],
};
const body = Buffer.from('d8:announce0:e');

function defaultAnswer(operation: string): Record<string, unknown> {
  if (operation === 'list_indexers') return indexers;
  if (operation === 'search') return { kind: 'releases', releases: [release] };
  return { kind: 'metainfo', data: body.toString('base64') };
}

async function fixture(
  options: { timeoutMs?: number; clock?: { now: number }; expiresAtMs?: number } = {},
) {
  const folder = await mkdtemp('/tmp/pctv-search-');
  const path = join(folder, 'search.sock');
  const connections = new Set<Socket>();
  const received: Received[] = [];
  const clock = options.clock ?? { now };
  let answer: (request: Received, socket: Socket) => void = (request, socket) =>
    respond(request, socket);

  function respond(request: Received, socket: Socket, reply: Reply = {}) {
    const payload =
      reply.body ??
      Buffer.from(
        JSON.stringify({
          requestId: request.value.requestId,
          version: 7,
          ...(reply.value && 'kind' in reply.value ? {} : defaultAnswer(request.value.operation)),
          ...reply.value,
        }),
      );
    const mac = createHmac('sha256', key)
      .update('pctv-native-response-v1\n' + request.value.requestId + '\n')
      .update(payload)
      .digest();
    if (reply.corruptMac) mac[0] = (mac[0] ?? 0) ^ 1;
    const header = Buffer.alloc(4);
    header.writeUInt32BE(reply.declaredLength ?? payload.length);
    socket.end(
      Buffer.concat([header, payload, mac, ...(reply.trailing ? [Buffer.from('x')] : [])]),
    );
  }

  const server = createServer({ allowHalfOpen: true }, (socket) => {
    connections.add(socket);
    socket.on('error', () => undefined);
    socket.on('close', () => connections.delete(socket));
    const chunks: Buffer[] = [];
    socket.on('data', (part: Buffer) => chunks.push(part));
    socket.on('end', () => {
      const frame = Buffer.concat(chunks);
      const size = frame.readUInt32BE();
      expect(size).toBeLessThanOrEqual(16 * 1024);
      expect(frame.length).toBe(size + 36);
      const payload = frame.subarray(4, -32);
      expect(frame.subarray(-32)).toEqual(
        createHmac('sha256', key).update('pctv-native-request-v1\n').update(payload).digest(),
      );
      const raw = payload.toString('utf8');
      const request = { raw, value: JSON.parse(raw) } as Received;
      received.push(request);
      answer(request, socket);
    });
  });
  await new Promise<void>((ready, reject) => {
    server.once('error', reject);
    server.listen(path, ready);
  });
  await chmod(path, 0o600);
  cleanup.push(async () => {
    for (const connection of connections) connection.destroy();
    await new Promise<void>((ready, reject) =>
      server.close((error) => (error ? reject(error) : ready())),
    );
    await rm(folder, { recursive: true, force: true });
  });
  const transport = createNativeSearchTransport({
    socketPath: path,
    credential: {
      name: 'retrieval-search-test',
      key,
      expiresAtMs: options.expiresAtMs ?? now + 60_000,
    },
    now: () => clock.now,
    timeoutMs: options.timeoutMs ?? 1000,
  });
  return {
    path,
    folder,
    transport,
    received,
    respond,
    clock,
    answer: (handler: typeof answer) => {
      answer = handler;
    },
    reply: (reply: Reply) => {
      answer = (request, socket) => respond(request, socket, reply);
    },
  };
}

describe('happy path', () => {
  it('lists indexers with a canonical, fresh, version 7 request', async () => {
    const h = await fixture();
    expect(await h.transport.listIndexers(signal())).toEqual({
      indexers: indexers.indexers,
      statuses: indexers.statuses,
    });
    const [request] = h.received;
    expect(request?.value).toEqual({
      issuedAtMs: now,
      operation: 'list_indexers',
      requestId: expect.stringMatching(
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
      ),
      validUntilMs: now + 5000,
      version: 7,
    });
    expect(request?.raw).toBe(canonicalJson(request?.value));
  });

  it('searches one indexer for a film and returns the releases with and without a locator', async () => {
    const h = await fixture();
    h.reply({
      value: {
        kind: 'releases',
        releases: [
          { ...release, locator: LOCATOR },
          { ...release, infoHash: null },
        ],
      },
    });
    const releases = await h.transport.search(
      { indexerId: 7, tmdbId: 10331, query: 'Night of the Living Dead' },
      signal(),
    );
    expect(releases).toEqual([
      { ...release, locator: LOCATOR },
      { ...release, infoHash: null },
    ]);
    expect(h.received[0]?.value).toMatchObject({
      operation: 'search',
      categories: [2000],
      indexerId: 7,
      kind: 'movie',
      query: 'Night of the Living Dead',
      tmdbId: 10331,
    });
    expect(h.received[0]?.raw).toBe(canonicalJson(h.received[0]?.value));
  });

  it('answers an empty release list as an empty array, not as unavailable', async () => {
    const h = await fixture();
    h.reply({ value: { kind: 'releases', releases: [] } });
    expect(await h.transport.search({ indexerId: 7, tmdbId: 1, query: 'x' }, signal())).toEqual([]);
  });

  it('reads a torrent body as bytes', async () => {
    const h = await fixture();
    const data = await h.transport.readMetainfo(LOCATOR, signal());
    expect(data).toBeInstanceOf(Uint8Array);
    expect(Buffer.from(data as Uint8Array)).toEqual(body);
    expect(h.received[0]?.value).toMatchObject({ operation: 'read_metainfo', locator: LOCATOR });
  });

  it('accepts a torrent body of exactly the 2 MiB limit', async () => {
    const h = await fixture();
    h.reply({
      value: { kind: 'metainfo', data: Buffer.alloc(MAX_METAINFO, 1).toString('base64') },
    });
    expect(((await h.transport.readMetainfo(LOCATOR, signal())) as Uint8Array).length).toBe(
      MAX_METAINFO,
    );
  });

  it('serves several requests one after the other', async () => {
    const h = await fixture();
    await h.transport.listIndexers(signal());
    await h.transport.readMetainfo(LOCATOR, signal());
    await h.transport.listIndexers(signal());
    expect(new Set(h.received.map((r) => r.value.requestId)).size).toBe(3);
  });
});

describe('categorical answers', () => {
  it('maps unavailable to undefined for every operation', async () => {
    const h = await fixture();
    h.reply({ value: { kind: 'unavailable' } });
    expect(await h.transport.listIndexers(signal())).toBeUndefined();
    expect(
      await h.transport.search({ indexerId: 7, tmdbId: 1, query: 'x' }, signal()),
    ).toBeUndefined();
    expect(await h.transport.readMetainfo(LOCATOR, signal())).toBeUndefined();
  });

  it('maps locator_unknown to its own marker for a torrent body', async () => {
    const h = await fixture();
    h.reply({ value: { kind: 'locator_unknown' } });
    expect(await h.transport.readMetainfo(LOCATOR, signal())).toBe('locator_unknown');
  });

  it('refuses locator_unknown for an operation that carries no locator', async () => {
    const h = await fixture();
    h.reply({ value: { kind: 'locator_unknown' } });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('response invalid');
    await expect(
      h.transport.search({ indexerId: 7, tmdbId: 1, query: 'x' }, signal()),
    ).rejects.toThrow('response invalid');
  });

  it.each(['unavailable', 'locator_unknown'])(
    'refuses %s that carries extra fields',
    async (kind) => {
      const h = await fixture();
      h.reply({ value: { kind, detail: 'PRIVATE' } });
      await expect(h.transport.readMetainfo(LOCATOR, signal())).rejects.toThrow('response invalid');
    },
  );
});

describe('response evidence', () => {
  it.each([
    ['another request id', { requestId: '11111111-1111-4111-8111-111111111111' }],
    ['a missing request id', { requestId: undefined }],
    ['version 6', { version: 6 }],
    ['version as text', { version: '7' }],
    ['a missing version', { version: undefined }],
    ['a missing kind', { kind: undefined }],
    ['the kind of another operation', { kind: 'releases', releases: [] }],
    ['an unknown kind', { kind: 'snapshot' }],
  ])('refuses %s', async (_name, value) => {
    const h = await fixture();
    h.reply({ value });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('response invalid');
  });

  it.each([
    ['an array', '[]'],
    ['null', 'null'],
    ['a string', '"x"'],
    ['a number', '7'],
  ])('refuses a signed body that is %s', async (_name, text) => {
    const h = await fixture();
    h.reply({ body: Buffer.from(text) });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('response invalid');
  });

  it('refuses a body that is not JSON', async () => {
    const h = await fixture();
    h.reply({ body: Buffer.from('not json') });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow();
  });

  it('refuses a body that is not strictly UTF-8', async () => {
    const h = await fixture();
    h.reply({ body: Buffer.from([0x7b, 0xff, 0x7d]) });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('response encoding');
  });

  it('refuses a flipped MAC bit', async () => {
    const h = await fixture();
    h.reply({ corruptMac: true });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('unauthenticated');
  });

  it('refuses a MAC computed for another request id', async () => {
    const h = await fixture();
    h.answer((request, socket) =>
      h.respond({ ...request, value: { ...request.value, requestId: 'other' } }, socket, {
        value: { requestId: request.value.requestId },
      }),
    );
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('unauthenticated');
  });

  it('refuses a byte after the MAC', async () => {
    const h = await fixture();
    h.reply({ trailing: true });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('unconfirmed');
  });

  it.each([
    ['above the 4 MiB budget', 4 * 1024 * 1024 + 1],
    ['of zero length', 0],
  ])('refuses a response declared %s', async (_name, declaredLength) => {
    const h = await fixture();
    h.reply({ declaredLength });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('unconfirmed');
  });

  it('refuses a response that ends before its declared length', async () => {
    const h = await fixture();
    h.reply({ declaredLength: 10_000 });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('unconfirmed');
  });

  it('refuses a response that never comes within the deadline', async () => {
    const h = await fixture({ timeoutMs: 50 });
    h.answer(() => undefined);
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('unconfirmed');
  });
});

describe('answer shape', () => {
  it.each([
    [
      'an unknown indexer field',
      { indexers: [{ id: 7, enable: true, protocol: 'torrent', name: 'x' }] },
    ],
    ['a non-boolean enable', { indexers: [{ id: 7, enable: 1, protocol: 'torrent' }] }],
    ['an unknown protocol', { indexers: [{ id: 7, enable: true, protocol: 'usenet' }] }],
    ['an id of zero', { indexers: [{ id: 0, enable: true, protocol: 'torrent' }] }],
    ['an invalid disabledTill', { statuses: [{ indexerId: 7, disabledTill: 'tomorrow' }] }],
    [
      '1001 indexers',
      {
        indexers: Array.from({ length: 1001 }, (_, id) => ({
          id: id + 1,
          enable: true,
          protocol: 'torrent',
        })),
      },
    ],
    ['an extra top-level field', { extra: true }],
  ])('refuses an indexer inventory with %s', async (_name, fields) => {
    const h = await fixture();
    h.reply({ value: fields });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow();
  });

  it('accepts a disabledTill with an offset', async () => {
    const h = await fixture();
    h.reply({ value: { statuses: [{ indexerId: 7, disabledTill: '2026-11-27T12:05:00+01:00' }] } });
    expect((await h.transport.listIndexers(signal()))?.statuses[0]?.disabledTill).toBe(
      '2026-11-27T12:05:00+01:00',
    );
  });

  it.each([
    ['a short info hash', { infoHash: 'a'.repeat(39) }],
    ['an empty info hash', { infoHash: '' }],
    ['a zero size', { size: 0 }],
    ['a fractional size', { size: 1.5 }],
    ['negative seeders', { seeders: -1 }],
    ['an unknown field', { downloadUrl: 'http://private.invalid/' }],
    ['an upper-case locator', { locator: LOCATOR.toUpperCase() }],
    ['a short locator', { locator: LOCATOR.slice(1) }],
    ['an unknown protocol', { protocol: 'other-ish' }],
    ['an oversized guid', { guid: 'g'.repeat(4097) }],
    ['an empty guid', { guid: '' }],
    ['too many categories', { categories: Array.from({ length: 101 }, () => ({ id: 2000 })) }],
  ])('refuses a release with %s', async (_name, fields) => {
    const h = await fixture();
    h.reply({ value: { kind: 'releases', releases: [{ ...release, ...fields }] } });
    await expect(
      h.transport.search({ indexerId: 7, tmdbId: 1, query: 'x' }, signal()),
    ).rejects.toThrow();
  });

  it('refuses more than 100 releases', async () => {
    const h = await fixture();
    h.reply({ value: { kind: 'releases', releases: Array.from({ length: 101 }, () => release) } });
    await expect(
      h.transport.search({ indexerId: 7, tmdbId: 1, query: 'x' }, signal()),
    ).rejects.toThrow();
  });

  it('refuses a release that belongs to another indexer than the one asked', async () => {
    const h = await fixture();
    h.reply({
      value: { kind: 'releases', releases: [release, { ...release, indexerId: 8 }] },
    });
    await expect(
      h.transport.search({ indexerId: 7, tmdbId: 1, query: 'x' }, signal()),
    ).rejects.toThrow('response invalid');
  });

  it.each([
    ['text that is not base64', 'not base64!'],
    ['an empty body', ''],
    ['padding in the middle', 'AA==AA'],
  ])('refuses a torrent body that is %s', async (_name, data) => {
    const h = await fixture();
    h.reply({ value: { kind: 'metainfo', data } });
    await expect(h.transport.readMetainfo(LOCATOR, signal())).rejects.toThrow();
  });

  it('refuses a torrent body one byte over 2 MiB', async () => {
    const h = await fixture();
    h.reply({
      value: { kind: 'metainfo', data: Buffer.alloc(MAX_METAINFO + 1, 1).toString('base64') },
    });
    await expect(h.transport.readMetainfo(LOCATOR, signal())).rejects.toThrow('response invalid');
  });
});

describe('request building', () => {
  it('trims the query before sending it', async () => {
    const h = await fixture();
    await h.transport.search({ indexerId: 7, tmdbId: 1, query: '  A film \n' }, signal());
    expect(h.received[0]?.value['query']).toBe('A film');
  });

  it('keeps a query of exactly 200 code points and cuts 201', async () => {
    const h = await fixture();
    await h.transport.search({ indexerId: 7, tmdbId: 1, query: 'a'.repeat(200) }, signal());
    await h.transport.search({ indexerId: 7, tmdbId: 1, query: 'a'.repeat(201) }, signal());
    expect(h.received.map((r) => r.value['query'])).toEqual(['a'.repeat(200), 'a'.repeat(200)]);
  });

  it('cuts at 200 code points, never in the middle of an astral character', async () => {
    const h = await fixture();
    await h.transport.search(
      { indexerId: 7, tmdbId: 1, query: 'a'.repeat(199) + '\u{1F3AC}\u{1F3AC}' },
      signal(),
    );
    const query = h.received[0]?.value['query'] as string;
    expect(Array.from(query)).toHaveLength(200);
    expect(query).toBe('a'.repeat(199) + '\u{1F3AC}');
    expect(Buffer.from(query, 'utf8').toString('utf8')).toBe(query);
    expect(h.received[0]?.raw).toContain('\u{1F3AC}');
  });

  it('trims again when the cut leaves a trailing space', async () => {
    const h = await fixture();
    await h.transport.search({ indexerId: 7, tmdbId: 1, query: 'a'.repeat(199) + ' b' }, signal());
    expect(h.received[0]?.value['query']).toBe('a'.repeat(199));
  });

  it('stamps the request from the injected clock with a five second validity', async () => {
    const clock = { now: now + 123 };
    const h = await fixture({ clock });
    await h.transport.listIndexers(signal());
    expect(h.received[0]?.value).toMatchObject({
      issuedAtMs: now + 123,
      validUntilMs: now + 5123,
    });
  });

  it.each([
    ['an empty query', { indexerId: 7, tmdbId: 1, query: '' }],
    ['a blank query', { indexerId: 7, tmdbId: 1, query: ' \n\t ' }],
    ['an indexer id of zero', { indexerId: 0, tmdbId: 1, query: 'x' }],
    ['a fractional indexer id', { indexerId: 1.5, tmdbId: 1, query: 'x' }],
    ['an indexer id above int32', { indexerId: 2_147_483_648, tmdbId: 1, query: 'x' }],
    ['a tmdb id of zero', { indexerId: 7, tmdbId: 0, query: 'x' }],
    ['a negative tmdb id', { indexerId: 7, tmdbId: -3, query: 'x' }],
  ])('refuses %s without any IO', async (_name, query) => {
    const h = await fixture();
    await expect(h.transport.search(query, signal())).rejects.toThrow(RangeError);
    expect(h.received).toHaveLength(0);
  });

  it.each([
    ['upper case', LOCATOR.toUpperCase()],
    ['too short', LOCATOR.slice(1)],
    ['too long', LOCATOR + '0'],
    ['a path', '../../etc/passwd'],
    ['a trailing newline', LOCATOR + '\n'],
    ['empty', ''],
  ])('refuses a locator that is %s without any IO', async (_name, locator) => {
    const h = await fixture();
    await expect(h.transport.readMetainfo(locator, signal())).rejects.toThrow(RangeError);
    expect(h.received).toHaveLength(0);
  });

  it('performs no IO for a request already cancelled', async () => {
    const h = await fixture();
    const abort = new AbortController();
    abort.abort();
    await expect(h.transport.listIndexers(abort.signal)).rejects.toThrow();
    expect(h.received).toHaveLength(0);
  });
});

describe('one request at a time', () => {
  it('refuses a second call while one is in flight and recovers afterwards', async () => {
    const h = await fixture();
    let pending: { request: Received; socket: Socket } | undefined;
    h.answer((request, socket) => {
      pending = { request, socket };
    });
    const first = h.transport.listIndexers(signal());
    await expect.poll(() => pending).toBeDefined();
    await expect(h.transport.readMetainfo(LOCATOR, signal())).rejects.toThrow('busy');
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('busy');
    h.answer((request, socket) => h.respond(request, socket));
    h.respond(pending!.request, pending!.socket);
    expect(await first).toBeDefined();
    expect(await h.transport.listIndexers(signal())).toBeDefined();
  });

  it('frees the slot after a failed exchange', async () => {
    const h = await fixture();
    h.reply({ corruptMac: true });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('unauthenticated');
    h.reply({});
    expect(await h.transport.listIndexers(signal())).toBeDefined();
  });
});

describe('socket identity and credential', () => {
  it('refuses a socket that is not mode 0600', async () => {
    const h = await fixture();
    await chmod(h.path, 0o666);
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('socket unavailable');
    expect(h.received).toHaveLength(0);
  });

  it('refuses a private directory that is not mode 0700', async () => {
    const h = await fixture();
    await chmod(h.folder, 0o755);
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('socket unavailable');
    expect(h.received).toHaveLength(0);
  });

  it('fails when the socket does not exist', async () => {
    const h = await fixture();
    await rm(h.path);
    await expect(h.transport.listIndexers(signal())).rejects.toThrow();
  });

  it('refuses to send once the credential has expired', async () => {
    const clock = { now };
    const h = await fixture({ clock, expiresAtMs: now + 1000 });
    expect(await h.transport.listIndexers(signal())).toBeDefined();
    clock.now = now + 1000;
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('credential unavailable');
    expect(h.received).toHaveLength(1);
  });

  it('discards an answer that arrives after the credential expired', async () => {
    const clock = { now };
    const h = await fixture({ clock, expiresAtMs: now + 1000 });
    h.answer((request, socket) => {
      clock.now = now + 1000;
      h.respond(request, socket);
    });
    await expect(h.transport.listIndexers(signal())).rejects.toThrow('credential unavailable');
  });

  it('refuses an answer when the caller cancelled during the exchange', async () => {
    const h = await fixture();
    const abort = new AbortController();
    h.answer((request, socket) => {
      abort.abort();
      h.respond(request, socket);
    });
    await expect(h.transport.listIndexers(abort.signal)).rejects.toThrow();
  });
});

describe('configuration', () => {
  const credential = { name: 'retrieval-search-test', key, expiresAtMs: now + 60_000 };
  const make = (socketPath: string, overrides: Record<string, unknown> = {}) =>
    createNativeSearchTransport({
      socketPath,
      credential,
      now: () => now,
      ...overrides,
    });

  it('builds with a fixed absolute search.sock path', () => {
    expect(() => make('/tmp/pctv/search.sock')).not.toThrow();
  });

  it.each([
    ['another socket name', '/tmp/pctv/control.sock'],
    ['a relative path', 'tmp/search.sock'],
    ['a non-normalised path', '/tmp/a/../search.sock'],
    ['a path past the sun_path limit', '/' + 'd'.repeat(100) + '/search.sock'],
    ['a NUL byte', '/tmp/pc\0tv/search.sock'],
    ['a name that only ends like it', '/tmp/pctv/xsearch.sock'],
  ])('refuses %s', (_name, socketPath) => {
    expect(() => make(socketPath)).toThrow();
  });

  it.each([0, -1, 1.5, 45_001, Number.NaN])('refuses a timeout of %s', (timeoutMs) => {
    expect(() => make('/tmp/pctv/search.sock', { timeoutMs })).toThrow(RangeError);
  });

  it.each([
    ['an upper-case name', { name: 'Search' }],
    ['a name starting with a digit', { name: '1search' }],
    ['an over-long name', { name: 'a'.repeat(65) }],
    ['a 31-byte key', { key: key.subarray(1) }],
    ['an expired credential', { expiresAtMs: now }],
    ['an expiry in the past', { expiresAtMs: now - 1 }],
    ['an expiry beyond 90 days', { expiresAtMs: now + 90 * 86_400_000 + 1 }],
    ['a fractional expiry', { expiresAtMs: now + 0.5 }],
  ])('refuses %s', (_name, change) => {
    expect(() =>
      createNativeSearchTransport({
        socketPath: '/tmp/pctv/search.sock',
        credential: { ...credential, ...change },
        now: () => now,
      }),
    ).toThrow('credential unavailable');
  });

  it('accepts an expiry of exactly 90 days', () => {
    expect(() =>
      createNativeSearchTransport({
        socketPath: '/tmp/pctv/search.sock',
        credential: { ...credential, expiresAtMs: now + 90 * 86_400_000 },
        now: () => now,
      }),
    ).not.toThrow();
  });

  it('uses the wall clock when none is injected', async () => {
    const h = await fixture();
    const transport = createNativeSearchTransport({
      socketPath: h.path,
      credential: { name: 'retrieval-search-test', key, expiresAtMs: Date.now() + 60_000 },
    });
    expect(await transport.listIndexers(signal())).toBeDefined();
    const issued = h.received[0]?.value['issuedAtMs'];
    expect(issued).toBeGreaterThan(Date.now() - 5000);
    expect(issued).toBeLessThanOrEqual(Date.now());
  });

  it('copies the key so a caller cannot change it afterwards', async () => {
    const h = await fixture();
    const mutable = Uint8Array.from(key);
    const transport = createNativeSearchTransport({
      socketPath: h.path,
      credential: { name: 'retrieval-search-test', key: mutable, expiresAtMs: now + 60_000 },
      now: () => now,
    });
    mutable.fill(0);
    expect(await transport.listIndexers(signal())).toBeDefined();
  });
});

describe('isSearchLocator', () => {
  it.each([LOCATOR, 'f'.repeat(32), '0'.repeat(32)])('accepts %s', (value) => {
    expect(isSearchLocator(value)).toBe(true);
  });

  it.each([
    LOCATOR.toUpperCase(),
    LOCATOR.slice(1),
    LOCATOR + '0',
    LOCATOR.replace('0', 'g'),
    LOCATOR + '\n',
    '',
    undefined,
    null,
    7,
    {},
  ])('refuses %j', (value) => {
    expect(isSearchLocator(value)).toBe(false);
  });
});

describe('canonicalJson', () => {
  it('sorts keys at every depth and keeps array order', () => {
    expect(canonicalJson({ b: [3, 1, { z: 1, a: 2 }], a: { y: null, x: true } })).toBe(
      '{"a":{"x":true,"y":null},"b":[3,1,{"a":2,"z":1}]}',
    );
  });

  it('leaves non-ASCII text unescaped, as the Python encoder does', () => {
    expect(canonicalJson({ q: 'Café \u{1F3AC}' })).toBe('{"q":"Café \u{1F3AC}"}');
  });

  it('escapes quotes, backslashes and control characters like JSON', () => {
    expect(canonicalJson({ 'k"': 'a"b\\c\n\u0001' })).toBe('{"k\\"":"a\\"b\\\\c\\n\\u0001"}');
  });

  it.each([
    ['an empty object', {}, '{}'],
    ['an empty array', [], '[]'],
    ['a number', 7, '7'],
    ['null', null, 'null'],
  ])('encodes %s', (_name, value, text) => {
    expect(canonicalJson(value)).toBe(text);
  });
});
