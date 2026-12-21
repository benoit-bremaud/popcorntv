import { readFileSync } from 'node:fs';
import { expect, it, vi } from 'vitest';
import { createPrivateRetirementTransport } from './private-retirement-transport.js';
import type { PrivateRetirementReader } from './private-retirement-transport.js';
import type { RegistrationPlan } from './registration-repository.js';

const packet = readFileSync(new URL('./fixtures/registration-retired-v1.packet', import.meta.url));
const plan: RegistrationPlan = {
  attemptId: '11111111-1111-4111-8111-111111111111',
  targetId: '22222222-2222-4222-8222-222222222222',
  installationId: 'a'.repeat(16),
  clientId: 'b'.repeat(64),
  namespaceId: 'net:[1234]',
  storageId: '33333333-3333-4333-8333-333333333333',
  reference: 'c'.repeat(40),
  sourceId: 'private-source',
  sourceName: 'film-é.mp4',
  expectedBytes: 4,
  layoutFingerprint: 'd'.repeat(64),
  state: 'uncertain',
  dispatchedAtMs: 1_000_000,
};

it('decodes the shared exact Python packet with original plan and no remote proof flags', async () => {
  const read = vi.fn<PrivateRetirementReader>(async () => packet);
  const transport = createPrivateRetirementTransport(read, () => 1_000_000);
  const proof = await transport.readRetirement(plan, new AbortController().signal);
  expect(proof).toEqual({
    plan,
    observedAtMs: 1_000_000,
    dispatcherFenced: true,
    providerFinal: true,
  });
  expect(Object.isFrozen(proof)).toBe(true);
  expect(read).toHaveBeenCalledOnce();
});

const keys = Object.keys(plan) as (keyof RegistrationPlan)[];
it.each(keys)('refuses another original plan field: %s', async (key) => {
  const changed = { ...plan, [key]: typeof plan[key] === 'number' ? 5 : 'changed' };
  const transport = createPrivateRetirementTransport(
    async () => packet,
    () => 1_000_000,
  );
  expect(await transport.readRetirement(changed, new AbortController().signal)).toBeUndefined();
});

it.each([-1, 5000, 5001, Number.NaN])(
  'rechecks observation age %s after the private read',
  async (age) => {
    const transport = createPrivateRetirementTransport(
      async () => packet,
      () => 1_000_000 + age,
    );
    const proof = await transport.readRetirement(plan, new AbortController().signal);
    expect(proof !== undefined).toBe(age === 5000);
  },
);

const malformed = [
  Buffer.from(''),
  Buffer.alloc(16 * 1024 + 1),
  Buffer.from([0xff]),
  Buffer.from(packet.toString() + '\n'),
  Buffer.from(packet.toString().replace('"version":1', '"version":2')),
  Buffer.from(packet.toString().replace('"version":1', '"version":1,"version":1')),
  Buffer.from(packet.toString().replace('"version":1', '"extra":true,"version":1')),
  Buffer.from(packet.toString().replace('"observedAtMs":1000000', '"observedAtMs":1e6')),
  Buffer.from(packet.toString().replace('registration-retired', 'registration-stopped')),
];
it.each(malformed)(
  'rejects malformed, oversized or noncanonical private bytes %#',
  async (bytes) => {
    const transport = createPrivateRetirementTransport(
      async () => bytes,
      () => 1_000_000,
    );
    expect(await transport.readRetirement(plan, new AbortController().signal)).toBeUndefined();
  },
);

it('never contacts the reader for undispatched or accepted plans', async () => {
  const read = vi.fn<PrivateRetirementReader>();
  const transport = createPrivateRetirementTransport(read);
  expect(
    await transport.readRetirement({ ...plan, dispatchedAtMs: null }, new AbortController().signal),
  ).toBeUndefined();
  expect(
    await transport.readRetirement({ ...plan, state: 'accepted' }, new AbortController().signal),
  ).toBeUndefined();
  expect(read).not.toHaveBeenCalled();
});

it('decodes against a captured plan while the caller mutates its own object', async () => {
  const caller = { ...plan };
  const transport = createPrivateRetirementTransport(
    async (captured) => {
      expect(Object.isFrozen(captured)).toBe(true);
      expect(captured).not.toBe(caller);
      caller.clientId = 'replacement';
      return packet;
    },
    () => 1_000_000,
  );
  const proof = await transport.readRetirement(caller, new AbortController().signal);
  expect(proof?.plan).toEqual(plan);
  expect(caller.clientId).toBe('replacement');
});

it('suppresses a positive late reply after cancellation', async () => {
  const abort = new AbortController();
  const transport = createPrivateRetirementTransport(
    async () => {
      abort.abort();
      return packet;
    },
    () => 1_000_000,
  );
  await expect(transport.readRetirement(plan, abort.signal)).rejects.toThrow();
});
