import { createHash } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { eq, sql } from 'drizzle-orm';
import { afterEach, expect, it, vi } from 'vitest';
import { openDatabase } from '../db/index.js';
import type { AppDatabase } from '../db/index.js';
import { preparationAttempts, retrievalRegistrations, wishlist } from '../db/schema.js';
import { PreparationRequestRepository } from '../discover/preparation-request-repository.js';
import { createAccount } from '../test-fixtures.js';
import { MovieRetrievalTargetRepository } from './target-repository.js';
import {
  QbittorrentRegistration,
  confirmsStoppedRegistration,
} from './qbittorrent-registration.js';
import type { StoppedRegistrationTransport } from './qbittorrent-registration.js';
import { RegistrationRepository } from './registration-repository.js';
import type { RegistrationPlan } from './registration-repository.js';
import { fingerprintPreparationLayout } from './verified-ranges.js';

const tracker = 'https://tracker.example/announce';
const client = {
  installationId: 'private-installation',
  clientId: 'owned-client',
  namespaceId: 'private-namespace',
  storageId: 'private-storage',
};
const piece = createHash('sha1').update('abcd').digest();
const info = Buffer.concat([
  Buffer.from('d6:lengthi4e4:name9:movie.mp412:piece lengthi4e6:pieces20:'),
  piece,
  Buffer.from('e'),
]);
const metainfo = Buffer.concat([
  Buffer.from(`d8:announce${tracker.length}:${tracker}4:info`),
  info,
  Buffer.from('e'),
]);
const reference = createHash('sha1').update(info).digest('hex');
const layoutFingerprint = fingerprintPreparationLayout({
  fileSize: 4,
  pieceSize: 4,
  pieceHashes: [piece.toString('hex')],
});
const selection = {
  ...client,
  reference,
  sourceId: 'private-source',
  sourceName: 'movie.mp4',
  expectedBytes: 4,
  layoutFingerprint,
};
const opened: AppDatabase[] = [];
const controls: QbittorrentRegistration[] = [];
const folders: string[] = [];
afterEach(async () => {
  for (const control of controls.splice(0)) await control.drain();
  for (const db of opened.splice(0)) db.$client.close();
  for (const folder of folders.splice(0)) rmSync(folder, { recursive: true, force: true });
});

function snapshot(plan: RegistrationPlan, now: number) {
  const info = {
    hash: plan.reference,
    infohash_v1: plan.reference,
    infohash_v2: '',
    has_metadata: true,
    content_path: `/data/${plan.attemptId}/payload`,
    save_path: `/data/${plan.attemptId}`,
    auto_tmm: false,
    force_start: false,
    seq_dl: true,
    tags: `pctv-attempt-${plan.attemptId}`,
    total_size: 4,
    state: 'stoppedDL',
    dl_limit: 1,
    downloaded: 0,
    completed: 0,
    progress: 0,
  };
  const properties = {
    save_path: `/data/${plan.attemptId}`,
    total_size: 4,
    piece_size: 4,
    dl_limit: 1,
    total_downloaded: 0,
  };
  const raw = {
    client: {
      authority: { ...client, observedAtMs: now, vpnReady: true, ratePolicyEnforced: true },
      info: [info],
      properties,
      files: [{ index: 0, name: 'payload', size: 4 }],
      pieceHashes: [piece.toString('hex')],
      pieceStates: [0],
    },
    proof: {
      ...client,
      attemptId: plan.attemptId,
      observedAtMs: now,
      payloadWritesBlocked: true,
      dispatcherFinal: true,
      sourcePolicyEnforced: true,
    },
  };
  return { raw, info, properties };
}

function setup(path = ':memory:') {
  const db = openDatabase(path);
  opened.push(db);
  createAccount(db);
  let now = 1_000_000;
  let authorized = true;
  let sourceAllowed = true;
  let available = true;
  let allowed = [tracker];
  const targets = new MovieRetrievalTargetRepository(db);
  const targetId = targets.ensureMovie(1);
  const preparation = new PreparationRequestRepository(db, { now: () => new Date(now) });
  preparation.resolveLocal(targetId, 'needs_preparation', new Date(now + 1000));
  const repository = new RegistrationRepository(
    db,
    () => authorized,
    () => now,
  );
  const registerStopped = vi.fn<StoppedRegistrationTransport['registerStopped']>(
    async (plan, bytes, permit) => {
      expect(repository.find(plan.attemptId)?.dispatchedAtMs).toBe(now);
      expect(permit()).toBe(true);
      expect(bytes.byteLength).toBeGreaterThan(0);
    },
  );
  const read = vi.fn<StoppedRegistrationTransport['read']>(async (plan) =>
    available ? snapshot(plan, now).raw : undefined,
  );
  const logger = { warn: vi.fn() };
  const make = (repo = repository) => {
    const control = new QbittorrentRegistration(
      repo,
      { registerStopped, read },
      client,
      () => allowed,
      () => sourceAllowed,
      logger,
      () => now,
      10_000,
    );
    controls.push(control);
    return control;
  };
  const control = make();
  const request = {
    targetId,
    sourceId: selection.sourceId,
    reference,
    expectedBytes: 4,
    metainfo: new Uint8Array(metainfo),
  };
  return {
    db,
    targets,
    targetId,
    preparation,
    repository,
    control,
    make,
    registerStopped,
    read,
    request,
    logger,
    time: () => now,
    advance: (ms: number) => {
      now += ms;
    },
    authorize: (value: boolean) => {
      authorized = value;
    },
    source: (value: boolean) => {
      sourceAllowed = value;
    },
    available: (value: boolean) => {
      available = value;
    },
    allow: (value: string[]) => {
      allowed = value;
    },
  };
}

function dispatched(h: ReturnType<typeof setup>): RegistrationPlan {
  const claim = h.repository.claim(h.targetId, selection);
  if (claim.state !== 'created') throw new Error('Expected fresh registration claim');
  expect(h.repository.beginDispatch(claim.plan)).toBe(true);
  const plan = h.repository.find(claim.plan.attemptId);
  if (!plan) throw new Error('Expected persisted registration');
  return plan;
}

it('registers once from transient demand without creating a wish or a cache generation', async () => {
  const h = setup();
  // The original default claim still requires a real wishlist interest.
  expect(h.preparation.claim(h.targetId, 'qbittorrent')).toBeNull();
  const result = await h.control.submit(h.request);
  expect(result.state).toBe('accepted');
  expect(h.registerStopped).toHaveBeenCalledTimes(1);
  expect(h.db.select().from(wishlist).all()).toEqual([]);
  expect(
    h.db.$client.prepare('SELECT count(*) AS count FROM retrieval_cache_generations').get(),
  ).toEqual({ count: 0 });
  expect(h.db.select().from(preparationAttempts).get()).toMatchObject({
    state: 'accepted',
    upstreamReference: reference,
  });
  expect((await h.control.submit(h.request)).state).toBe('accepted');
  expect(h.registerStopped).toHaveBeenCalledTimes(1);
});

it('refuses unauthorized, stale local evidence or unqualified source before reserving an attempt', async () => {
  const denied = setup();
  denied.authorize(false);
  const expired = setup();
  expired.advance(1000);
  const source = setup();
  source.source(false);
  const metadata = setup();
  metadata.request.metainfo.fill(0);
  for (const h of [denied, expired, source, metadata]) {
    expect((await h.control.submit(h.request)).state).toBe('refused');
    expect(h.registerStopped).not.toHaveBeenCalled();
    expect(h.db.select().from(preparationAttempts).all()).toEqual([]);
  }
});

it('rolls back the uncertain attempt if writing its immutable plan fails', () => {
  const h = setup();
  h.db.run(
    sql.raw(
      "CREATE TRIGGER reject_registration BEFORE INSERT ON retrieval_registrations BEGIN SELECT RAISE(ABORT, 'fixture rejection'); END",
    ),
  );
  expect(() => h.repository.claim(h.targetId, selection)).toThrow('fixture rejection');
  expect(h.db.select().from(preparationAttempts).all()).toEqual([]);
});

it('keeps undispatched crash records lookup-only and binds the original source/client', async () => {
  const h = setup();
  const claim = h.repository.claim(h.targetId, selection);
  expect(claim.state).toBe('created');
  expect((await h.control.submit(h.request)).state).toBe('uncertain');
  expect(h.registerStopped).not.toHaveBeenCalled();
  expect(h.read).not.toHaveBeenCalled();
  expect(h.repository.claim(h.targetId, { ...selection, clientId: 'replacement' }).state).toBe(
    'conflict',
  );
  expect(h.repository.claim(h.targetId, { ...selection, reference: 'b'.repeat(40) }).state).toBe(
    'conflict',
  );
});

it('persists single dispatch and client blocking across independent connections and restart', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'pctv-registration-'));
  folders.push(folder);
  const path = join(folder, 'database.sqlite');
  const h = setup(path);
  h.available(false);
  const first = await h.control.submit(h.request);
  if (first.state !== 'uncertain') throw new Error('Expected uncertain dispatch');
  const db = openDatabase(path);
  opened.push(db);
  const repository = new RegistrationRepository(db, () => true, h.time);
  const plan = repository.pending(client);
  if (!plan) throw new Error('Expected plan after restart');
  expect(repository.beginDispatch(plan)).toBe(false);
  const otherTarget = h.targets.ensureMovie(2);
  h.preparation.resolveLocal(otherTarget, 'needs_preparation', new Date(h.time() + 1000));
  expect(repository.claim(otherTarget, { ...selection, reference: 'b'.repeat(40) }).state).toBe(
    'refused',
  );
  expect((await h.make(repository).submit(h.request)).state).toBe('uncertain');
  expect(h.registerStopped).toHaveBeenCalledTimes(1);
  h.available(true);
  expect((await h.make(repository).reconcile(plan.attemptId)).state).toBe('accepted');
  expect(repository.pending(client)).toBeUndefined();
  expect(repository.claim(otherTarget, selection).state).toBe('conflict');
  expect(repository.claim(otherTarget, { ...selection, reference: 'b'.repeat(40) }).state).toBe(
    'created',
  );
  expect(repository.claim(otherTarget, selection).state).toBe('conflict');
});

it('does not trust an add receipt or empty lookup and never redispatches a failed POST', async () => {
  const h = setup();
  h.available(false);
  h.registerStopped.mockRejectedValue(new Error('PRIVATE transport details'));
  const result = await h.control.submit(h.request);
  expect(result.state).toBe('uncertain');
  expect((await h.control.submit(h.request)).state).toBe('uncertain');
  expect(h.registerStopped).toHaveBeenCalledTimes(1);
  expect(h.db.select().from(preparationAttempts).get()).toMatchObject({
    state: 'uncertain',
    upstreamReference: null,
  });
  expect(JSON.stringify(h.logger.warn.mock.calls)).not.toContain('PRIVATE');
});

it('withdraws dispatch permission when live demand, source policy or trackers change during private proofs', async () => {
  for (const kind of ['demand', 'source', 'trackers'] as const) {
    const h = setup();
    h.registerStopped.mockImplementation(async (_plan, _bytes, permit) => {
      if (kind === 'demand') h.authorize(false);
      if (kind === 'source') h.source(false);
      if (kind === 'trackers') h.allow([]);
      expect(permit()).toBe(false);
      throw new Error('Private dispatcher refused');
    });
    expect((await h.control.submit(h.request)).state).toBe('uncertain');
    expect(h.db.select().from(preparationAttempts).get()?.state).toBe('uncertain');
  }
});

type Snapshot = ReturnType<typeof snapshot>;
const invalidProofs: { name: string; alter: (value: Snapshot) => void }[] = [
  {
    name: 'writer not final',
    alter: ({ raw }) => {
      raw.proof.dispatcherFinal = false;
    },
  },
  {
    name: 'payload writable',
    alter: ({ raw }) => {
      raw.proof.payloadWritesBlocked = false;
    },
  },
  {
    name: 'source policy missing',
    alter: ({ raw }) => {
      raw.proof.sourcePolicyEnforced = false;
    },
  },
  {
    name: 'replaced client',
    alter: ({ raw }) => {
      raw.proof.clientId = 'replacement';
    },
  },
  {
    name: 'wrong attempt',
    alter: ({ raw }) => {
      raw.proof.attemptId = 'wrong';
    },
  },
  {
    name: 'old proof',
    alter: ({ raw }) => {
      raw.proof.observedAtMs -= 5001;
    },
  },
  {
    name: 'future proof',
    alter: ({ raw }) => {
      raw.proof.observedAtMs += 1;
    },
  },
  {
    name: 'wrong path',
    alter: ({ info }) => {
      info.content_path = '/data/foreign/payload';
    },
  },
  {
    name: 'wrong tag',
    alter: ({ info }) => {
      info.tags = 'foreign';
    },
  },
  {
    name: 'running transfer',
    alter: ({ info }) => {
      info.state = 'downloading';
    },
  },
  {
    name: 'downloaded bytes',
    alter: ({ info }) => {
      info.downloaded = 1;
    },
  },
  {
    name: 'completed bytes',
    alter: ({ info }) => {
      info.completed = 1;
    },
  },
  {
    name: 'progress',
    alter: ({ info }) => {
      info.progress = 0.1;
    },
  },
  {
    name: 'download counter',
    alter: ({ properties }) => {
      properties.total_downloaded = 1;
    },
  },
  {
    name: 'partial piece',
    alter: ({ raw }) => {
      raw.client.pieceStates = [1];
    },
  },
  {
    name: 'completed piece',
    alter: ({ raw }) => {
      raw.client.pieceStates = [2];
    },
  },
];
it.each(invalidProofs)('refuses positive acceptance with $name', async ({ alter }) => {
  const h = setup();
  const plan = dispatched(h);
  h.advance(10_000);
  const candidate = snapshot(plan, h.time());
  alter(candidate);
  expect(confirmsStoppedRegistration(plan, candidate.raw, h.time())).toBe(false);
  h.read.mockResolvedValue(candidate.raw);
  expect((await h.control.reconcile(plan.attemptId)).state).toBe('uncertain');
  expect(h.repository.find(plan.attemptId)?.state).toBe('uncertain');
});

it('rejects a fresh client snapshot taken before the committed dispatch', () => {
  const h = setup();
  const plan = dispatched(h);
  const candidate = snapshot(plan, h.time());
  candidate.raw.client.authority.observedAtMs -= 1;
  expect(confirmsStoppedRegistration(plan, candidate.raw, h.time())).toBe(false);
});

it('reconciles an exact stopped source after demand expires without granting cache or start', async () => {
  const h = setup();
  const plan = dispatched(h);
  h.authorize(false);
  h.advance(10_000);
  expect(h.repository.isDispatchCurrent(plan)).toBe(false);
  expect((await h.control.reconcile(plan.attemptId)).state).toBe('accepted');
  expect(h.registerStopped).not.toHaveBeenCalled();
});

it('rechecks source eligibility after the awaited positive snapshot', async () => {
  const h = setup();
  const plan = dispatched(h);
  h.read.mockImplementation(async (stored) => {
    h.source(false);
    return snapshot(stored, h.time()).raw;
  });
  expect((await h.control.reconcile(plan.attemptId)).state).toBe('uncertain');
  expect(h.repository.find(plan.attemptId)?.state).toBe('uncertain');
});

it('retains the occupied channel after cancellation until an uncooperative dispatch settles', async () => {
  const h = setup();
  let finish: () => void = () => undefined;
  h.registerStopped.mockImplementation(
    async () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  const abort = new AbortController();
  const first = h.control.submit(h.request, abort.signal);
  abort.abort();
  expect((await first).state).toBe('uncertain');
  expect((await h.control.submit(h.request)).state).toBe('busy');
  finish();
  expect(await h.control.drain()).toBe(true);
  expect(h.read).not.toHaveBeenCalled();
  expect(h.db.select().from(preparationAttempts).get()?.state).toBe('uncertain');
});

it('freezes persisted plan fields and refuses alteration before dispatch or acceptance', () => {
  const h = setup();
  const plan = dispatched(h);
  expect(Object.isFrozen(plan)).toBe(true);
  expect(h.repository.accept({ ...plan, reference: 'b'.repeat(40) })).toBe(false);
  expect(h.repository.isDispatchCurrent({ ...plan, storageId: 'replacement' })).toBe(false);
  expect(
    h.db
      .select()
      .from(retrievalRegistrations)
      .where(eq(retrievalRegistrations.attemptId, plan.attemptId))
      .get()?.reference,
  ).toBe(reference);
});
