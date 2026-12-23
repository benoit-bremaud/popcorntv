import { createHmac } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { afterEach, expect, it, vi } from 'vitest';
import type { CacheGeneration } from './cache-repository.js';
import { createNativeMovieTransports } from './native-control-transport.js';
import * as socket from './native-socket.js';

const key = Buffer.alloc(32, 7);
const client = {
  clientId: 'b'.repeat(64),
  installationId: 'a'.repeat(16),
  namespaceId: 'net:[1234]',
  storageId: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
};
const binding = {
  attemptId: '11111111-1111-4111-8111-111111111111',
  backend: 'qbittorrent',
  expectedBytes: 123,
  generationId: '22222222-2222-4222-8222-222222222222',
  layoutFingerprint: 'd'.repeat(64),
  sourceId: 'private-source',
  upstreamReference: 'c'.repeat(40),
};
const generation: CacheGeneration = {
  ...binding,
  id: binding.generationId,
  cacheObject: null,
  reconciledEpoch: null,
  coverageRevision: 0,
  verifiedRanges: [],
  reservedBytes: 4096,
  lastOpenedAt: 0,
  lastPlayedAt: null,
  favourite: false,
  priority: 0,
};
const identity = { device: '66309', directoryInode: '12', inode: '18446744073709551615' };
const signal = new AbortController().signal;
afterEach(() => {
  vi.restoreAllMocks();
});

function fixture(overrides: object | null = {}) {
  let now = 100_000;
  const requests: string[] = [];
  vi.spyOn(socket, 'verifyNativeSocket').mockResolvedValue(undefined);
  const exchange = vi.spyOn(socket, 'exchangeNativeFrame').mockImplementation(async ({ frame }) => {
    const body = frame.subarray(4, -32).toString();
    requests.push(body);
    const { requestId } = JSON.parse(body) as { requestId: string };
    now += 20_000;
    const snapshot = { ...identity, generationId: generation.id, observedAtMs: now, ...overrides };
    const payload = Buffer.from(
      JSON.stringify(
        overrides === null
          ? { kind: 'unavailable', requestId, version: 8 }
          : { kind: 'payload', requestId, snapshot, version: 8 },
      ),
    );
    const mac = createHmac('sha256', key)
      .update('pctv-native-response-v1\n' + requestId + '\n')
      .update(payload)
      .digest();
    return Buffer.concat([payload, mac]);
  });
  const { createPayload } = createNativeMovieTransports({
    client,
    credential: { name: 'payload-test', key, expiresAtMs: 200_000 },
    socketPath: '/tmp/control.sock',
    now: () => now,
  });
  return { createPayload, requests, exchange };
}

it('retries the same reservation with a fresh authenticated envelope after lost confirmation', async () => {
  const { createPayload, requests, exchange } = fixture();
  exchange.mockRejectedValueOnce(new Error('lost'));
  await expect(createPayload(generation, signal)).rejects.toThrow('unconfirmed');
  await expect(createPayload(generation, signal)).resolves.toEqual(identity);
  await expect(createPayload(generation, signal)).resolves.toEqual(identity);
  expect(exchange).toHaveBeenCalledWith(expect.objectContaining({ timeoutMs: 30_000 }));
  const ids = requests.map((body, index) => {
    const { requestId } = JSON.parse(body) as { requestId: string };
    const issuedAtMs = 100_000 + index * 20_000;
    expect(body).toBe(
      JSON.stringify({
        binding,
        client,
        issuedAtMs,
        operation: 'create_payload',
        rate: null,
        requestId,
        validUntilMs: issuedAtMs + 5000,
        version: 8,
      }),
    );
    return requestId;
  });
  expect(new Set(ids).size).toBe(2);
});

it('preserves uncertainty on explicit refusal', async () => {
  await expect(fixture(null).createPayload(generation, signal)).resolves.toBeUndefined();
});

it.each([
  { device: 1 },
  { device: '0' },
  { directoryInode: '01' },
  { inode: '18446744073709551616' },
  { inode: '-1' },
  { generationId: binding.attemptId },
  { observedAtMs: 120_001 },
  { observedAtMs: 99_999 },
  { observedAtMs: 119_999.5 },
  { observedAtMs: 114_999 },
  { extra: true },
])('rejects invalid payload evidence %j', async (invalid) => {
  await expect(fixture(invalid).createPayload(generation, signal)).rejects.toThrow();
});

it('does not send an invalid binding or cancelled request', async () => {
  const { createPayload, exchange } = fixture();
  await expect(createPayload({ ...generation, id: generation.attemptId }, signal)).rejects.toThrow(
    'binding',
  );
  await expect(createPayload(generation, AbortSignal.abort())).rejects.toThrow('unconfirmed');
  expect(exchange).not.toHaveBeenCalled();
});

const requestIdOverride = vi.hoisted(() => ({ value: '' }));
vi.mock('node:crypto', async (importOriginal) => {
  const crypto = await importOriginal<{ randomUUID: () => string }>();
  return { ...crypto, randomUUID: () => requestIdOverride.value || crypto.randomUUID() };
});

it('exchanges the exact signed v8 frames shared with the Python service', async () => {
  const contract = JSON.parse(
    readFileSync(
      new URL('../../../../scripts/tests/fixtures/native-film-v8.json', import.meta.url),
      'utf8',
    ),
  ) as {
    keyHex: string;
    nowMs: number;
    credentialName: string;
    credentialExpiresAtMs: number;
    requests: [
      {
        request: { binding: typeof binding; client: typeof client; requestId: string };
        body: string;
        macHex: string;
      },
    ];
    responses: { name: string; body: string; macHex: string }[];
  };
  const [{ request, body, macHex }] = contract.requests;
  const { createPayload } = createNativeMovieTransports({
    client: request.client,
    credential: {
      name: contract.credentialName,
      key: Buffer.from(contract.keyHex, 'hex'),
      expiresAtMs: contract.credentialExpiresAtMs,
    },
    socketPath: '/tmp/control.sock',
    now: () => contract.nowMs,
  });
  vi.spyOn(socket, 'verifyNativeSocket').mockResolvedValue(undefined);
  const exchange = vi.spyOn(socket, 'exchangeNativeFrame');
  expect(contract.responses.map((reply) => reply.name)).toEqual(['payload', 'unavailable']);
  for (const reply of contract.responses) {
    requestIdOverride.value = request.requestId;
    try {
      exchange.mockResolvedValueOnce(
        Buffer.concat([Buffer.from(reply.body), Buffer.from(reply.macHex, 'hex')]),
      );
      const result = await createPayload(
        {
          ...generation,
          ...request.binding,
          id: request.binding.generationId,
          reservedBytes: request.binding.expectedBytes,
        },
        signal,
      );
      expect(result).toEqual(reply.name === 'payload' ? identity : undefined);
      const frame = exchange.mock.lastCall![0].frame;
      expect(frame.readUInt32BE()).toBe(Buffer.byteLength(body));
      expect(frame.subarray(4)).toEqual(
        Buffer.concat([Buffer.from(body), Buffer.from(macHex, 'hex')]),
      );
    } finally {
      requestIdOverride.value = '';
    }
  }
});
