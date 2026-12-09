import type { RegistrationRetirementTransport } from './qbittorrent-registration.js';
import type { RegistrationPlan, RegistrationRetirementProof } from './registration-repository.js';

/** Fixed private operator boundary, never the qBittorrent API or a browser-supplied response.
 * Its implementation owns authentication, framing, byte limits and cancellation while reading.
 * Canonical packet validation cannot establish the provenance of an arbitrary reader.
 */
export type PrivateRetirementReader = (
  plan: RegistrationPlan,
  signal: AbortSignal,
) => Promise<Uint8Array | undefined>;

const MAX_BYTES = 16 * 1024;

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Decode only the canonical versioned Python receipt for the original dispatched plan. */
function decode(
  raw: Uint8Array,
  plan: RegistrationPlan,
  now: number,
): RegistrationRetirementProof | undefined {
  if (raw.byteLength < 1 || raw.byteLength > MAX_BYTES) return undefined;
  const bytes = Buffer.from(raw);
  const text = bytes.toString('utf8');
  if (!bytes.equals(Buffer.from(text, 'utf8'))) return undefined;
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    // log: n/a — malformed private evidence becomes explicit uncertainty in the caller.
    return undefined;
  }
  if (
    !record(value) ||
    !Number.isSafeInteger(now) ||
    now < 0 ||
    typeof value.observedAtMs !== 'number' ||
    !Number.isSafeInteger(value.observedAtMs) ||
    plan.dispatchedAtMs === null ||
    value.observedAtMs < plan.dispatchedAtMs ||
    value.observedAtMs > now ||
    now - value.observedAtMs > 5000
  )
    return undefined;
  // Fixed ASCII key order matches Python sort_keys. Reconstruction rejects extra fields,
  // duplicate keys, alternate number representations and any changed immutable plan field.
  const expected = {
    kind: 'registration-retired',
    observedAtMs: value.observedAtMs,
    plan: {
      attemptId: plan.attemptId,
      clientId: plan.clientId,
      dispatchedAtMs: plan.dispatchedAtMs,
      expectedBytes: plan.expectedBytes,
      installationId: plan.installationId,
      layoutFingerprint: plan.layoutFingerprint,
      namespaceId: plan.namespaceId,
      reference: plan.reference,
      sourceId: plan.sourceId,
      sourceName: plan.sourceName,
      state: 'uncertain',
      storageId: plan.storageId,
      targetId: plan.targetId,
    },
    version: 1,
  };
  if (text !== JSON.stringify(expected)) return undefined;
  return Object.freeze({
    plan,
    observedAtMs: value.observedAtMs,
    dispatcherFenced: true,
    providerFinal: true,
  });
}

/** Adapt a separately qualified local reader without configuring or enabling an endpoint. */
export function createPrivateRetirementTransport(
  read: PrivateRetirementReader,
  now: () => number = Date.now,
): RegistrationRetirementTransport {
  return {
    async readRetirement(plan, signal) {
      signal.throwIfAborted();
      if (plan.state !== 'uncertain' || plan.dispatchedAtMs === null) return undefined;
      const captured = Object.freeze({ ...plan });
      const raw = await read(captured, signal);
      signal.throwIfAborted();
      return raw ? decode(raw, captured, now()) : undefined;
    },
  };
}
