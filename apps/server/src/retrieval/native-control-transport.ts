import { createHash, createHmac, randomUUID, timingSafeEqual } from 'node:crypto';
import { lstat, realpath } from 'node:fs/promises';
import { createConnection } from 'node:net';
import { basename, dirname, isAbsolute, resolve } from 'node:path';
import type {
  QualifiedProwlarrSource,
  ProwlarrMetainfoSelection,
} from './prowlarr-metainfo-reader.js';
import type { CacheTransport } from './cache.js';
import type { CacheGeneration } from './cache-repository.js';
import { observeQbittorrentTransfer } from './qbittorrent-control.js';
import { hasControlChar } from '../library/path-guard.js';
import type {
  QbittorrentBinding,
  QbittorrentClientIdentity,
  QbittorrentControlTransport,
  QbittorrentSnapshot,
} from './qbittorrent-control.js';
import type {
  StoppedRegistrationSnapshot,
  StoppedRegistrationTransport,
} from './qbittorrent-registration.js';
import type { RegistrationPlan } from './registration-repository.js';

const MAX_REQUEST = 3 * 1024 * 1024;
const MAX_RESPONSE = 4 * 1024 * 1024;
const REQUEST_DOMAIN = 'pctv-native-request-v1\n';
const RESPONSE_DOMAIN = 'pctv-native-response-v1\n';
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const CLIENT_KEYS = ['clientId', 'installationId', 'namespaceId', 'storageId'] as const;

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function exact(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return (
    Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key))
  );
}

export interface NativeControlTransportOptions {
  readonly socketPath: string;
  readonly client: QbittorrentClientIdentity;
  /** Private operator-provisioned material, never environment/argv or browser input. */
  readonly credential: {
    readonly name: string;
    readonly key: Uint8Array;
    readonly expiresAtMs: number;
  };
  readonly now?: () => number;
  readonly timeoutMs?: number;
}

/** Actual authenticated Unix-socket implementation of the existing private control contract.
 * Public cancellation cannot close a dispatched private operation before remote drain.
 * Native operator authority/configuration must be independently qualified before composition.
 */
export function createNativeControlTransport(
  options: NativeControlTransportOptions,
): QbittorrentControlTransport {
  return createNativeMovieTransports(options).control;
}

/** One serialized authenticated channel for registration and already-owned transfer control. */
export function createNativeMovieTransports(options: NativeControlTransportOptions): {
  readonly observeSource: (
    selection: ProwlarrMetainfoSelection,
    signal: AbortSignal,
  ) => Promise<QualifiedProwlarrSource | undefined>;
  readonly retire: CacheTransport['retire'];
  readonly inventory: (
    bindings: readonly QbittorrentBinding[],
    signal: AbortSignal,
  ) => Promise<boolean>;
  readonly control: QbittorrentControlTransport;
  readonly register: StoppedRegistrationTransport;
  readonly relocate: (
    plan: RegistrationPlan,
    generation: CacheGeneration,
    signal: AbortSignal,
  ) => Promise<boolean>;
} {
  const path = options.socketPath;
  const client = Object.freeze({
    clientId: options.client.clientId,
    installationId: options.client.installationId,
    namespaceId: options.client.namespaceId,
    storageId: options.client.storageId,
  });
  const key = Buffer.from(options.credential.key);
  const name = options.credential.name;
  const expiresAt = options.credential.expiresAtMs;
  const now = options.now ?? Date.now;
  const timeoutMs = options.timeoutMs ?? 45_000;
  let active = false;
  let preparing = false;

  function credential(): void {
    const stamp = now();
    if (
      !/^[a-z][a-z0-9-]{0,63}$/.test(name) ||
      key.length !== 32 ||
      !Number.isSafeInteger(stamp) ||
      stamp < 0 ||
      !Number.isSafeInteger(expiresAt) ||
      expiresAt <= stamp ||
      expiresAt > stamp + 90 * 86_400_000
    )
      throw new Error('Private native credential unavailable');
  }
  credential();
  if (
    !isAbsolute(path) ||
    path !== resolve(path) ||
    basename(path) !== 'control.sock' ||
    Buffer.byteLength(path) > 103 ||
    path.includes('\0') ||
    !Number.isSafeInteger(timeoutMs) ||
    timeoutMs < 1 ||
    timeoutMs > 45_000 ||
    !/^[a-f0-9]{64}$/.test(client.clientId) ||
    !/^[a-f0-9]{16}$/.test(client.installationId) ||
    !/^net:\[[1-9][0-9]{0,19}\]$/.test(client.namespaceId) ||
    !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(client.storageId)
  )
    throw new RangeError('Invalid private native control configuration');

  function capture(binding: QbittorrentBinding): QbittorrentBinding {
    const value = Object.freeze({
      attemptId: binding.attemptId,
      backend: binding.backend,
      expectedBytes: binding.expectedBytes,
      generationId: binding.generationId,
      layoutFingerprint: binding.layoutFingerprint,
      sourceId: binding.sourceId,
      upstreamReference: binding.upstreamReference,
    });
    if (
      !UUID.test(value.attemptId) ||
      !UUID.test(value.generationId) ||
      value.attemptId === value.generationId ||
      value.backend !== 'qbittorrent' ||
      !Number.isSafeInteger(value.expectedBytes) ||
      value.expectedBytes < 1 ||
      !/^[a-f0-9]{64}$/.test(value.layoutFingerprint) ||
      typeof value.sourceId !== 'string' ||
      value.sourceId.length < 1 ||
      value.sourceId.length > 256 ||
      hasControlChar(value.sourceId) ||
      !/^[a-f0-9]{40}$/.test(value.upstreamReference)
    )
      throw new RangeError('Invalid private native binding');
    return value;
  }

  async function socketIdentity(): Promise<void> {
    const parent = dirname(path);
    const [directory, socket, canonical] = await Promise.all([
      lstat(parent),
      lstat(path),
      realpath(parent),
    ]);
    if (
      process.getuid?.() !== 1000 ||
      process.getgid?.() !== 1000 ||
      canonical !== parent ||
      !directory.isDirectory() ||
      directory.uid !== 1000 ||
      (directory.mode & 0o7777) !== 0o700 ||
      !socket.isSocket() ||
      socket.uid !== 1000 ||
      (socket.mode & 0o7777) !== 0o600
    )
      throw new Error('Private native socket unavailable');
  }

  function exchange(frame: Buffer, signal: AbortSignal, permit?: () => boolean): Promise<Buffer> {
    return new Promise((accept, reject) => {
      const socket = createConnection({ path, allowHalfOpen: true });
      const header = Buffer.alloc(4);
      let head = 0;
      let written = 0;
      let response: Buffer | undefined;
      let ended = false;
      let sent = false;
      let failed = false;
      const fail = () => {
        failed = true;
        socket.destroy();
      };
      const cancel = () => {
        if (!sent) fail();
      };
      const timer = setTimeout(fail, timeoutMs);
      signal.addEventListener('abort', cancel, { once: true });
      socket.once('connect', () => {
        try {
          if (signal.aborted || (permit && !permit())) {
            fail();
            return;
          }
        } catch {
          fail();
          return;
        }
        sent = true;
        signal.removeEventListener('abort', cancel);
        socket.end(frame);
      });
      socket.on('data', (data: Buffer) => {
        let offset = 0;
        if (head < 4) {
          const count = Math.min(4 - head, data.length);
          data.copy(header, head, 0, count);
          head += count;
          offset = count;
          if (head === 4) {
            const length = header.readUInt32BE();
            if (length < 1 || length > MAX_RESPONSE) {
              fail();
              return;
            }
            response = Buffer.alloc(length + 32);
          }
        }
        if (response) {
          if (written + data.length - offset > response.length) {
            fail();
            return;
          }
          data.copy(response, written, offset);
          written += data.length - offset;
        }
      });
      socket.on('error', fail);
      socket.once('end', () => {
        ended = true;
        socket.destroy();
      });
      socket.once('close', () => {
        clearTimeout(timer);
        signal.removeEventListener('abort', cancel);
        if (failed || !ended || !response || written !== response.length)
          reject(new Error('Private native control unconfirmed'));
        else accept(response);
      });
    });
  }

  function snapshot(value: unknown): QbittorrentSnapshot {
    if (
      !record(value) ||
      !exact(value, ['authority', 'info', 'properties', 'files', 'pieceHashes', 'pieceStates']) ||
      !record(value.authority)
    )
      throw new Error('Private native control unconfirmed');
    const proof = value.authority;
    const stamp = now();
    if (
      !exact(proof, [...CLIENT_KEYS, 'observedAtMs', 'vpnReady', 'ratePolicyEnforced']) ||
      !CLIENT_KEYS.every((field) => proof[field] === client[field]) ||
      typeof proof.observedAtMs !== 'number' ||
      !Number.isSafeInteger(proof.observedAtMs) ||
      proof.observedAtMs < 0 ||
      proof.observedAtMs > stamp ||
      stamp - proof.observedAtMs > 5000 ||
      typeof proof.vpnReady !== 'boolean' ||
      typeof proof.ratePolicyEnforced !== 'boolean'
    )
      throw new Error('Private native control unconfirmed');
    return {
      authority: {
        ...client,
        observedAtMs: proof.observedAtMs,
        vpnReady: proof.vpnReady,
        ratePolicyEnforced: proof.ratePolicyEnforced,
      },
      info: value.info,
      properties: value.properties,
      files: value.files,
      pieceHashes: value.pieceHashes,
      pieceStates: value.pieceStates,
    };
  }

  async function request(
    selected: object | string,
    operation: string,
    rate: number | null,
    signal: AbortSignal,
    registration?: { readonly artifact: string | null; readonly permit?: () => boolean },
    preparation?: {
      readonly destination: Readonly<{ device: string; directoryInode: string; inode: string }>;
    },
    internal = false,
  ): Promise<unknown> {
    if (active || (preparing && !internal)) throw new Error('Private native control busy');
    active = true;
    try {
      credential();
      signal.throwIfAborted();
      await socketIdentity();
      signal.throwIfAborted();
      const stamp = now();
      const requestId = randomUUID();
      const version =
        operation === 'observe_source'
          ? 6
          : operation === 'read_retirement'
            ? 5
            : operation === 'inventory'
              ? 4
              : registration
                ? 2
                : preparation
                  ? 3
                  : 1;
      if (registration?.permit && !registration.permit())
        throw new Error('Private registration dispatch withdrawn');
      const body = Buffer.from(
        JSON.stringify({
          ...(registration ? { artifact: registration.artifact } : {}),
          binding: selected,
          client,
          ...(preparation ? { destination: preparation.destination } : {}),
          issuedAtMs: stamp,
          operation,
          rate,
          requestId,
          validUntilMs: stamp + 5000,
          version,
        }),
        'utf8',
      );
      if (
        body.length > (registration ? MAX_REQUEST : 16 * 1024) ||
        stamp + 5000 > Number.MAX_SAFE_INTEGER
      )
        throw new Error('Private native request budget');
      const prefix = Buffer.alloc(4);
      prefix.writeUInt32BE(body.length);
      const mac = createHmac('sha256', key).update(REQUEST_DOMAIN).update(body).digest();
      const response = await exchange(
        Buffer.concat([prefix, body, mac]),
        signal,
        registration?.permit,
      );
      credential();
      signal.throwIfAborted();
      const payload = response.subarray(0, -32);
      const expected = createHmac('sha256', key)
        .update(RESPONSE_DOMAIN + requestId + '\n')
        .update(payload)
        .digest();
      if (!timingSafeEqual(expected, response.subarray(-32)))
        throw new Error('Private native response unauthenticated');
      const text = payload.toString('utf8');
      if (!payload.equals(Buffer.from(text, 'utf8')))
        throw new Error('Private native response encoding');
      const reply: unknown = JSON.parse(text);
      if (!record(reply) || reply.version !== version || reply.requestId !== requestId)
        throw new Error('Private native response invalid');
      if (reply.kind === 'unavailable' && exact(reply, ['kind', 'requestId', 'version']))
        return undefined;
      if (
        reply.kind !==
          ['snapshot', 'registration', 'preparation', 'inventory', 'retirement', 'source'][
            version - 1
          ] ||
        !exact(reply, ['kind', 'requestId', 'snapshot', 'version'])
      )
        throw new Error('Private native response invalid');
      return reply.snapshot;
    } catch {
      // log: n/a — the control coordinator records sanitized uncertainty; no local path or key escapes.
      throw new Error('Private native control unconfirmed');
    } finally {
      active = false;
    }
  }

  const control: QbittorrentControlTransport = {
    async read(binding, signal) {
      const raw = await request(capture(binding), 'read', null, signal);
      return raw === undefined ? undefined : snapshot(raw);
    },
    async post(command, signal) {
      const binding = capture(command.binding);
      const fields = Object.freeze({ ...command.fields });
      if (
        !CLIENT_KEYS.every((field) => command.client[field] === client[field]) ||
        fields.hashes !== binding.upstreamReference
      )
        throw new RangeError('Invalid private native command identity');
      const operations = {
        '/api/v2/torrents/stop': 'stop',
        '/api/v2/torrents/start': 'start',
        '/api/v2/torrents/setDownloadLimit': 'set_rate',
      } as const;
      if (!Object.hasOwn(operations, command.path))
        throw new RangeError('Invalid private native command');
      const operation = operations[command.path];
      const rate = operation === 'set_rate' ? Number(fields.limit) : null;
      if (
        !operation ||
        !exact(fields, operation === 'set_rate' ? ['hashes', 'limit'] : ['hashes']) ||
        (operation === 'set_rate' &&
          (typeof fields.limit !== 'string' ||
            !/^[1-9][0-9]*$/.test(fields.limit) ||
            !Number.isSafeInteger(rate) ||
            rate === null ||
            rate > 2_147_483_647))
      )
        throw new RangeError('Invalid private native command');
      const raw = await request(binding, operation, rate, signal);
      if (raw === undefined) throw new Error('Private native command unavailable');
      snapshot(raw);
    },
  };

  function registrationBinding(plan: RegistrationPlan) {
    const value = Object.freeze({
      attemptId: plan.attemptId,
      dispatchedAtMs: plan.dispatchedAtMs,
      expectedBytes: plan.expectedBytes,
      layoutFingerprint: plan.layoutFingerprint,
      reference: plan.reference,
      sourceId: plan.sourceId,
      sourceName: plan.sourceName,
      targetId: plan.targetId,
    });
    if (
      !CLIENT_KEYS.every((field) => plan[field] === client[field]) ||
      !UUID.test(value.attemptId) ||
      !UUID.test(value.targetId) ||
      !Number.isSafeInteger(value.dispatchedAtMs) ||
      value.dispatchedAtMs === null ||
      value.dispatchedAtMs < 0 ||
      value.dispatchedAtMs > now() ||
      !Number.isSafeInteger(value.expectedBytes) ||
      value.expectedBytes < 1 ||
      !/^[a-f0-9]{64}$/.test(value.layoutFingerprint) ||
      !/^[a-f0-9]{40}$/.test(value.reference) ||
      typeof value.sourceId !== 'string' ||
      value.sourceId.length < 1 ||
      value.sourceId.length > 256 ||
      hasControlChar(value.sourceId) ||
      typeof value.sourceName !== 'string' ||
      Buffer.byteLength(value.sourceName) < 1 ||
      Buffer.byteLength(value.sourceName) > 255 ||
      hasControlChar(value.sourceName) ||
      /[\\/:]/.test(value.sourceName) ||
      ['.', '..'].includes(value.sourceName)
    )
      throw new RangeError('Invalid native registration plan');
    return value;
  }

  function registrationSnapshot(
    raw: unknown,
    plan: Pick<RegistrationPlan, 'attemptId' | 'dispatchedAtMs'>,
  ): StoppedRegistrationSnapshot | undefined {
    if (raw === undefined) return undefined;
    if (!record(raw) || !exact(raw, ['client', 'proof']) || !record(raw.proof))
      throw new Error('Private registration snapshot invalid');
    const proof = raw.proof;
    if (
      !exact(proof, [
        ...CLIENT_KEYS,
        'attemptId',
        'observedAtMs',
        'payloadWritesBlocked',
        'dispatcherFinal',
        'sourcePolicyEnforced',
      ]) ||
      !CLIENT_KEYS.every((field) => proof[field] === client[field]) ||
      proof.attemptId !== plan.attemptId ||
      typeof proof.observedAtMs !== 'number' ||
      !Number.isSafeInteger(proof.observedAtMs) ||
      proof.observedAtMs < (plan.dispatchedAtMs ?? 0) ||
      proof.observedAtMs > now() ||
      now() - proof.observedAtMs > 5000 ||
      proof.payloadWritesBlocked !== true ||
      proof.dispatcherFinal !== true ||
      proof.sourcePolicyEnforced !== true
    )
      throw new Error('Private registration snapshot unqualified');
    return {
      client: snapshot(raw.client),
      proof: {
        ...client,
        attemptId: plan.attemptId,
        observedAtMs: proof.observedAtMs,
        payloadWritesBlocked: true,
        dispatcherFinal: true,
        sourcePolicyEnforced: true,
      },
    };
  }

  const register: StoppedRegistrationTransport = {
    async registerStopped(plan, metainfo, canDispatch, signal) {
      const selected = registrationBinding(plan);
      if (
        plan.state !== 'uncertain' ||
        metainfo.byteLength < 1 ||
        metainfo.byteLength > 2 * 1024 * 1024
      )
        throw new RangeError('Invalid native registration artifact');
      const artifact = Buffer.from(metainfo).toString('base64');
      if (!canDispatch()) throw new Error('Private registration dispatch withdrawn');
      const result = await request(selected, 'register', null, signal, {
        artifact,
        permit: canDispatch,
      });
      if (!registrationSnapshot(result, selected))
        throw new Error('Private registration unavailable');
    },
    async read(plan, signal) {
      const selected = registrationBinding(plan);
      return registrationSnapshot(
        await request(selected, 'read_registration', null, signal, { artifact: null }),
        selected,
      );
    },
  };
  function captureDestination(identity: NonNullable<CacheGeneration['cacheObject']>) {
    const destination = Object.freeze({
      device: identity.device,
      directoryInode: identity.directoryInode,
      inode: identity.inode,
    });
    for (const value of Object.values(destination)) {
      if (!/^[1-9][0-9]{0,19}$/.test(value) || BigInt(value) >= 2n ** 64n)
        throw new RangeError('Invalid native preparation identity');
    }
    return destination;
  }

  // This read cannot stop or delete a client. Only the cache coordinator owns file release.
  const retire: CacheTransport['retire'] = async (transfer, signal) => {
    const binding = capture(transfer);
    const destination = captureDestination(transfer.cacheObject);
    const raw = await request(binding, 'read_retirement', null, signal, undefined, { destination });
    const stamp = now();
    if (
      !record(raw) ||
      !exact(raw, [
        'binding',
        'destination',
        'descriptorsClosed',
        'transferRemoved',
        'observedAtMs',
      ]) ||
      raw.descriptorsClosed !== true ||
      raw.transferRemoved !== true ||
      typeof raw.observedAtMs !== 'number' ||
      !Number.isSafeInteger(raw.observedAtMs) ||
      raw.observedAtMs < 0 ||
      raw.observedAtMs > stamp ||
      stamp - raw.observedAtMs > 5000 ||
      JSON.stringify(raw.binding) !== JSON.stringify(binding) ||
      JSON.stringify(raw.destination) !== JSON.stringify(destination)
    )
      return undefined;
    return { ...binding, transferRemoved: true, descriptorsClosed: true };
  };

  async function relocate(
    plan: RegistrationPlan,
    row: CacheGeneration,
    signal: AbortSignal,
  ): Promise<boolean> {
    if (active || preparing) throw new Error('Private native preparation busy');
    registrationBinding(plan);
    const binding = capture({
      attemptId: row.attemptId,
      backend: row.backend,
      expectedBytes: row.expectedBytes,
      generationId: row.id,
      layoutFingerprint: row.layoutFingerprint,
      sourceId: row.sourceId,
      upstreamReference: row.upstreamReference,
    });
    if (
      plan.state !== 'accepted' ||
      !row.cacheObject ||
      row.reconciledEpoch === null ||
      plan.attemptId !== binding.attemptId ||
      plan.reference !== binding.upstreamReference ||
      plan.sourceId !== binding.sourceId ||
      plan.expectedBytes !== binding.expectedBytes ||
      plan.layoutFingerprint !== binding.layoutFingerprint
    )
      throw new RangeError('Invalid native preparation binding');
    const destination = captureDestination(row.cacheObject);
    preparing = true;
    try {
      for (const operation of ['relocate', 'promote'] as const) {
        const raw = await request(
          binding,
          operation,
          null,
          signal,
          undefined,
          { destination },
          true,
        );
        if (raw === undefined) return false;
        if (
          !record(raw) ||
          !exact(raw, ['generationId', 'observedAtMs', 'operation']) ||
          raw.generationId !== binding.generationId ||
          raw.operation !== operation ||
          typeof raw.observedAtMs !== 'number' ||
          !Number.isSafeInteger(raw.observedAtMs) ||
          raw.observedAtMs < 0 ||
          raw.observedAtMs > now() ||
          now() - raw.observedAtMs > 5000
        )
          throw new Error('Private native preparation unconfirmed');
      }
      const raw = await request(binding, 'read', null, signal, undefined, undefined, true);
      if (raw === undefined) return false;
      const observed = observeQbittorrentTransfer(binding, client, snapshot(raw), now());
      return (
        observed !== undefined &&
        observed.phase === 'paused' &&
        observed.vpnReady &&
        observed.ratePolicyEnforced &&
        observed.sequential
      );
    } finally {
      preparing = false;
    }
  }
  async function inventory(
    bindings: readonly QbittorrentBinding[],
    signal: AbortSignal,
  ): Promise<boolean> {
    signal.throwIfAborted();
    if (bindings.length > 129) return false;
    const jobs = bindings
      .map(capture)
      .sort((a, b) => (a.attemptId < b.attemptId ? -1 : a.attemptId > b.attemptId ? 1 : 0));
    for (const field of ['attemptId', 'generationId', 'upstreamReference'] as const) {
      if (new Set(jobs.map((job) => job[field])).size !== jobs.length) return false;
    }
    const digest = createHash('sha256').update(JSON.stringify(jobs)).digest('hex');
    const result = await request(digest, 'inventory', null, signal);
    const stamp = now();
    return (
      record(result) &&
      exact(result, ['digest', 'observedAtMs']) &&
      result.digest === digest &&
      typeof result.observedAtMs === 'number' &&
      Number.isSafeInteger(result.observedAtMs) &&
      result.observedAtMs >= 0 &&
      result.observedAtMs <= stamp &&
      stamp - result.observedAtMs <= 5000
    );
  }
  async function observeSource(
    selection: ProwlarrMetainfoSelection,
    signal: AbortSignal,
  ): Promise<QualifiedProwlarrSource | undefined> {
    const { sourceId, metainfoPath } = selection;
    const digest = createHash('sha256')
      .update(JSON.stringify([sourceId, metainfoPath]))
      .digest('hex');
    const raw = await request(digest, 'observe_source', null, signal);
    if (!record(raw) || raw.digest !== digest) return undefined;
    const {
      origin,
      containerId,
      imageId,
      networkNamespace,
      policyFingerprint,
      maximumMetainfoBytes,
      maximumBytesPerSecond,
      observedAtMs,
    } = raw;
    if (
      typeof origin !== 'string' ||
      typeof containerId !== 'string' ||
      typeof imageId !== 'string' ||
      typeof networkNamespace !== 'string' ||
      typeof policyFingerprint !== 'string' ||
      typeof maximumMetainfoBytes !== 'number' ||
      typeof maximumBytesPerSecond !== 'number' ||
      typeof observedAtMs !== 'number'
    )
      return undefined;
    return {
      sourceId,
      metainfoPath,
      origin,
      containerId,
      imageId,
      networkNamespace,
      policyFingerprint,
      maximumMetainfoBytes,
      maximumBytesPerSecond,
      observedAtMs,
    };
  }
  return { control, register, relocate, inventory, retire, observeSource };
}
