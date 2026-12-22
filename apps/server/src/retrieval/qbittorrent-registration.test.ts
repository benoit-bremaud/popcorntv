import { createHash } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { eq, sql } from 'drizzle-orm';
import { afterEach, expect, it, vi } from 'vitest';
import { openDatabase } from '../db/index.js';
import type { AppDatabase } from '../db/index.js';
import {
  preparationAttempts,
  movieSourceSearches,
  preparationTargets,
  retrievalCacheGenerations,
  retrievalRegistrations,
  wishlist,
} from '../db/schema.js';
import { PreparationRequestRepository } from '../discover/preparation-request-repository.js';
import { SourceSearchRepository } from '../discover/source-search-repository.js';
import { createAccount } from '../test-fixtures.js';
import { MovieRetrievalTargetRepository } from './target-repository.js';
import {
  QbittorrentRegistration,
  confirmsStoppedRegistration,
} from './qbittorrent-registration.js';
import type {
  RegistrationRetirementTransport,
  StoppedRegistrationTransport,
} from './qbittorrent-registration.js';
import { RegistrationRepository } from './registration-repository.js';
import type { RegistrationPlan, RegistrationRetirementProof } from './registration-repository.js';
import { MovieSourcePreparation } from './source-preparation.js';
import type { SelectedMetainfoReader } from './source-preparation.js';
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
  for (const [h, state] of [
    [denied, 'refused'],
    [expired, 'refused'],
    [source, 'inadmissible'],
    [metadata, 'inadmissible'],
  ] as const) {
    expect((await h.control.submit(h.request)).state).toBe(state);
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

function retirement(plan: RegistrationPlan, now: number): RegistrationRetirementProof {
  return { plan, observedAtMs: now, dispatcherFenced: true, providerFinal: true };
}

it('retires only with independent finality and requires a new local resolution before another claim', async () => {
  const h = setup();
  const plan = dispatched(h);
  h.authorize(false);
  h.source(false);
  h.advance(10_000);
  const readRetirement = vi.fn<RegistrationRetirementTransport['readRetirement']>(async (stored) =>
    retirement(stored, h.time()),
  );
  expect(await h.control.reconcileRetirement(plan.attemptId, { readRetirement })).toEqual({
    state: 'retired',
    attemptId: plan.attemptId,
  });
  expect(h.db.select().from(preparationAttempts).get()).toMatchObject({
    id: plan.attemptId,
    state: 'retired',
    retirementReason: 'not_accepted',
    upstreamReference: null,
  });
  expect(h.db.select().from(retrievalRegistrations).get()).toMatchObject(selection);
  expect(h.db.select().from(preparationTargets).get()).toMatchObject({
    resolution: 'unresolved',
    observedAtMs: null,
    validUntilMs: null,
  });
  expect(h.db.select().from(retrievalCacheGenerations).all()).toEqual([]);
  expect(h.repository.pending(client)).toBeUndefined();
  h.authorize(true);
  expect(h.repository.claim(h.targetId, selection).state).toBe('refused');
  h.preparation.resolveLocal(h.targetId, 'needs_preparation', new Date(h.time() + 1000));
  const next = h.repository.claim(h.targetId, selection);
  expect(next.state).toBe('created');
  if (next.state !== 'created') throw new Error('Expected fresh attempt after re-resolution');
  expect(next.plan.attemptId).not.toBe(plan.attemptId);
  expect(h.repository.beginDispatch(plan)).toBe(false);
  expect(h.repository.accept(plan)).toBe(false);
  expect(h.registerStopped).not.toHaveBeenCalled();
  expect(h.read).not.toHaveBeenCalled();
});

it('recovers durable retirement through another connection without asking the provider again', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'pctv-retirement-'));
  folders.push(folder);
  const path = join(folder, 'database.sqlite');
  const h = setup(path);
  const plan = dispatched(h);
  expect(h.repository.retireUnaccepted(plan, retirement(plan, h.time()))).toBe(true);
  const db = openDatabase(path);
  opened.push(db);
  const repository = new RegistrationRepository(db, () => false, h.time);
  const readRetirement = vi.fn<RegistrationRetirementTransport['readRetirement']>();
  expect(await h.make(repository).reconcileRetirement(plan.attemptId, { readRetirement })).toEqual({
    state: 'retired',
    attemptId: plan.attemptId,
  });
  expect(readRetirement).not.toHaveBeenCalled();
  expect(repository.isRetiredUnaccepted(plan.attemptId, { ...client, clientId: 'other' })).toBe(
    false,
  );
  expect((await h.control.reconcile(plan.attemptId)).state).toBe('refused');
});

const retirementPlanMismatches: readonly Partial<RegistrationPlan>[] = [
  { attemptId: 'other' },
  { targetId: 'other' },
  { state: 'accepted' },
  { installationId: 'other' },
  { clientId: 'other' },
  { namespaceId: 'other' },
  { storageId: 'other' },
  { reference: 'b'.repeat(40) },
  { sourceId: 'other' },
  { sourceName: 'other.mp4' },
  { expectedBytes: 5 },
  { layoutFingerprint: 'b'.repeat(64) },
  { dispatchedAtMs: null },
];
it.each(retirementPlanMismatches)(
  'retains uncertainty for changed retirement binding %j',
  async (changes) => {
    const h = setup();
    const plan = dispatched(h);
    const proof = retirement({ ...plan, ...changes }, h.time());
    expect(
      (
        await h.control.reconcileRetirement(plan.attemptId, {
          readRetirement: async () => proof,
        })
      ).state,
    ).toBe('uncertain');
    expect(h.repository.find(plan.attemptId)?.state).toBe('uncertain');
    expect(h.repository.pending(client)?.attemptId).toBe(plan.attemptId);
    expect(h.repository.retireUnaccepted({ ...plan, ...changes }, retirement(plan, h.time()))).toBe(
      false,
    );
  },
);

it.each([-1, 5000, 5001, Number.NaN])(
  'checks retirement observation age %s at the write transaction',
  async (age) => {
    const h = setup();
    const plan = dispatched(h);
    h.advance(6000);
    const proof = retirement(plan, h.time() - age);
    expect(
      (
        await h.control.reconcileRetirement(plan.attemptId, {
          readRetirement: async () => proof,
        })
      ).state,
    ).toBe(age === 5000 ? 'retired' : 'uncertain');
  },
);

it('refuses pre-dispatch retirement evidence with internally consistent time', () => {
  const h = setup();
  const plan = dispatched(h);
  expect(h.repository.retireUnaccepted(plan, retirement(plan, h.time() - 1))).toBe(false);
});

it.each(['dispatcherFenced', 'providerFinal'] as const)(
  'requires independent %s evidence',
  async (key) => {
    const h = setup();
    const plan = dispatched(h);
    expect(
      (
        await h.control.reconcileRetirement(plan.attemptId, {
          readRetirement: async () => ({ ...retirement(plan, h.time()), [key]: false }),
        })
      ).state,
    ).toBe('uncertain');
  },
);

it('keeps absent or failed provider observation uncertain without ordinary client lookup', async () => {
  const h = setup();
  const plan = dispatched(h);
  expect(
    (
      await h.control.reconcileRetirement(plan.attemptId, {
        readRetirement: async () => undefined,
      })
    ).state,
  ).toBe('uncertain');
  expect(
    (
      await h.control.reconcileRetirement(plan.attemptId, {
        readRetirement: async () => {
          throw new Error('Boundary unavailable');
        },
      })
    ).state,
  ).toBe('uncertain');
  expect(h.repository.find(plan.attemptId)?.state).toBe('uncertain');
  expect(h.read).not.toHaveBeenCalled();
  expect(h.registerStopped).not.toHaveBeenCalled();
});

it('does not retire work accepted by another connection while finality was being observed', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'pctv-retirement-race-'));
  folders.push(folder);
  const path = join(folder, 'database.sqlite');
  const h = setup(path);
  const otherDb = openDatabase(path);
  opened.push(otherDb);
  const otherRepository = new RegistrationRepository(otherDb, () => true, h.time);
  const plan = dispatched(h);
  expect(
    (
      await h.control.reconcileRetirement(plan.attemptId, {
        readRetirement: async () => {
          expect(otherRepository.accept(plan)).toBe(true);
          return retirement(plan, h.time());
        },
      })
    ).state,
  ).toBe('uncertain');
  expect(h.repository.find(plan.attemptId)?.state).toBe('accepted');
  expect(h.repository.isRetiredUnaccepted(plan.attemptId, client)).toBe(false);
});

it('can retire an undispatched crash reservation only with independent finality', async () => {
  const h = setup();
  const claim = h.repository.claim(h.targetId, selection);
  if (claim.state !== 'created') throw new Error('Expected fresh reservation');
  const plan = claim.plan;
  expect(
    (
      await h.control.reconcileRetirement(plan.attemptId, {
        readRetirement: async () => retirement(plan, h.time()),
      })
    ).state,
  ).toBe('retired');
  expect(h.registerStopped).not.toHaveBeenCalled();
});

it('refuses unknown, accepted or foreign-client attempts before provider observation', async () => {
  const h = setup();
  const plan = dispatched(h);
  const readRetirement = vi.fn<RegistrationRetirementTransport['readRetirement']>();
  expect((await h.control.reconcileRetirement('unknown', { readRetirement })).state).toBe(
    'refused',
  );
  h.db.update(retrievalRegistrations).set({ clientId: 'foreign' }).run();
  expect((await h.control.reconcileRetirement(plan.attemptId, { readRetirement })).state).toBe(
    'refused',
  );
  h.db.update(retrievalRegistrations).set({ clientId: client.clientId }).run();
  expect(h.repository.accept(plan)).toBe(true);
  expect((await h.control.reconcileRetirement(plan.attemptId, { readRetirement })).state).toBe(
    'refused',
  );
  expect(readRetirement).not.toHaveBeenCalled();
});

it('retains the occupied channel after cancelled retirement until its provider settles', async () => {
  const h = setup();
  const plan = dispatched(h);
  let finish: (value: RegistrationRetirementProof) => void = () => undefined;
  const abort = new AbortController();
  const first = h.control.reconcileRetirement(
    plan.attemptId,
    {
      readRetirement: async () =>
        new Promise<RegistrationRetirementProof>((resolve) => {
          finish = resolve;
        }),
    },
    abort.signal,
  );
  abort.abort();
  expect((await first).state).toBe('uncertain');
  expect((await h.control.submit(h.request)).state).toBe('busy');
  expect((await h.control.reconcile(plan.attemptId)).state).toBe('busy');
  finish(retirement(plan, h.time()));
  expect(await h.control.drain()).toBe(true);
  expect(h.repository.find(plan.attemptId)?.state).toBe('uncertain');
});

it('rolls back attempt retirement when resetting local availability fails', async () => {
  const h = setup();
  const plan = dispatched(h);
  h.db.$client
    .exec(`CREATE TRIGGER refuse_retirement_resolution BEFORE UPDATE ON preparation_targets
    BEGIN SELECT RAISE(ABORT, 'synthetic availability reset failure'); END`);
  expect(
    (
      await h.control.reconcileRetirement(plan.attemptId, {
        readRetirement: async () => retirement(plan, h.time()),
      })
    ).state,
  ).toBe('uncertain');
  expect(h.repository.find(plan.attemptId)?.state).toBe('uncertain');
  expect(h.db.select().from(preparationTargets).get()?.resolution).toBe('needs_preparation');
  expect(h.repository.pending(client)?.attemptId).toBe(plan.attemptId);
});

function sourcePreparation(h: ReturnType<typeof setup>) {
  const sources = new SourceSearchRepository(h.db, h.time);
  const token = sources.claim(1);
  if (typeof token !== 'string') throw new Error('Expected fresh search lease');
  sources.finish(1, token, 'sources_found', [
    { reference, indexerId: 1, expectedBytes: 4, seeders: 10, originalLanguage: 'fr' },
  ]);
  const read = vi.fn<SelectedMetainfoReader>(async (_selection, canFetch) => {
    expect(canFetch()).toBe(true);
    return new Uint8Array(metainfo);
  });
  return {
    sources,
    read,
    service: new MovieSourcePreparation(
      sources,
      h.targets,
      h.repository,
      h.control,
      read,
      h.logger,
    ),
  };
}

it('composes fresh search, bounded metainfo admission and stopped registration without cache allocation', async () => {
  const h = setup();
  const p = sourcePreparation(h);
  const result = await p.service.prepare(h.targetId, 1);
  expect(result.state).toBe('accepted');
  expect(p.read).toHaveBeenCalledOnce();
  const selected = p.read.mock.calls[0]?.[0];
  expect(selected).toMatchObject({
    targetId: h.targetId,
    tmdbId: 1,
    reference,
    indexerId: 1,
    expectedBytes: 4,
  });
  expect(Object.isFrozen(selected)).toBe(true);
  expect(p.read.mock.calls[0]?.[1]()).toBe(false); // The retained fetch permit is withdrawn after claim.
  expect(h.registerStopped).toHaveBeenCalledOnce();
  expect(h.db.select().from(retrievalCacheGenerations).all()).toEqual([]);
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('accepted');
  expect(p.read).toHaveBeenCalledOnce();
  expect(h.registerStopped).toHaveBeenCalledOnce();
});

it('discovers and reconciles an old uncertain attempt before any new source IO', async () => {
  const h = setup();
  h.available(false);
  expect((await h.control.submit(h.request)).state).toBe('uncertain');
  const p = sourcePreparation(h);
  h.advance(10_000);
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('uncertain');
  expect(p.read).not.toHaveBeenCalled();
  expect(h.registerStopped).toHaveBeenCalledOnce();
});

it('refuses mismatched targets and unauthorized new preparation before reading metainfo', async () => {
  const h = setup();
  const p = sourcePreparation(h);
  expect((await p.service.prepare(h.targetId, 2)).state).toBe('refused');
  h.authorize(false);
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('refused');
  expect(p.read).not.toHaveBeenCalled();
});

it('rejects expired search evidence while local resolution and demand remain fresh', async () => {
  const h = setup();
  const p = sourcePreparation(h);
  h.preparation.resolveLocal(h.targetId, 'needs_preparation', new Date(h.time() + 500_000));
  h.advance(300_001);
  expect(h.repository.canPrepare(h.targetId)).toBe(true);
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('no_candidate');
  expect(p.read).not.toHaveBeenCalled();
});

it('withdraws the fetch predicate and refuses submission when authorized demand closes during IO', async () => {
  const h = setup();
  const p = sourcePreparation(h);
  p.read.mockImplementation(async (_selection, canFetch) => {
    expect(canFetch()).toBe(true);
    h.authorize(false);
    expect(canFetch()).toBe(false);
    return new Uint8Array(metainfo);
  });
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('refused');
  expect(h.registerStopped).not.toHaveBeenCalled();
  expect(h.repository.findTarget(h.targetId)).toBeUndefined();
});

it('keeps bounded or malformed metainfo out of registration', async () => {
  const h = setup();
  const p = sourcePreparation(h);
  p.read.mockResolvedValue(new Uint8Array(2 * 1024 * 1024 + 1));
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('unavailable');
  expect(p.read.mock.calls[0]?.[1]()).toBe(false);
  p.read.mockResolvedValue(new Uint8Array([1, 2, 3]));
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('refused');
  expect(p.read.mock.calls[1]?.[1]()).toBe(false);
  p.read.mockRejectedValue(new Error('Synthetic private read failure'));
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('unavailable');
  expect(p.read.mock.calls[2]?.[1]()).toBe(false);
  expect(h.registerStopped).not.toHaveBeenCalled();
  expect(h.repository.findTarget(h.targetId)).toBeUndefined();
});

it('falls back to the next candidate when metainfo is refused before any claim', async () => {
  const h = setup();
  const p = sourcePreparation(h);
  const [usable] = h.db.select().from(movieSourceSearches).get()?.candidates ?? [];
  if (!usable) throw new Error('Expected the fixture candidate');
  const unsupported = { ...usable, reference: 'b'.repeat(40), seeders: usable.seeders + 1 };
  h.db
    .update(movieSourceSearches)
    .set({ candidates: [unsupported, usable] })
    .run();
  p.read.mockImplementation(async (selected) =>
    selected.reference === unsupported.reference
      ? new Uint8Array([1, 2, 3])
      : new Uint8Array(metainfo),
  );
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('accepted');
  expect(p.read.mock.calls.map(([selected]) => selected.reference)).toEqual([
    unsupported.reference,
    usable.reference,
  ]);
  expect(h.registerStopped).toHaveBeenCalledOnce();
});

it('reconciles a concurrent reserved attempt rather than submitting the just-read candidate', async () => {
  const h = setup();
  const p = sourcePreparation(h);
  p.read.mockImplementation(async (_selected, canFetch) => {
    const claimed = h.repository.claim(h.targetId, selection);
    expect(claimed.state).toBe('created');
    expect(canFetch()).toBe(false);
    return new Uint8Array(metainfo);
  });
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('uncertain');
  expect(h.registerStopped).not.toHaveBeenCalled();
});

it('retains the source slot after cancellation until private metainfo IO settles', async () => {
  const h = setup();
  const p = sourcePreparation(h);
  let finish: (value: Uint8Array) => void = () => undefined;
  p.read.mockImplementation(
    async () =>
      new Promise<Uint8Array>((resolve) => {
        finish = resolve;
      }),
  );
  const abort = new AbortController();
  const first = p.service.prepare(h.targetId, 1, abort.signal);
  abort.abort();
  expect((await first).state).toBe('unavailable');
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('busy');
  finish(new Uint8Array(metainfo));
  expect(await p.service.drain()).toBe(true);
  expect(h.registerStopped).not.toHaveBeenCalled();
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('stopped');
});

const sourceRankingBase = {
  reference: 'a'.repeat(40),
  indexerId: 1,
  expectedBytes: 4,
  seeders: 10,
  originalLanguage: 'fr',
};
it.each([
  {
    name: 'higher seed count',
    candidates: [
      sourceRankingBase,
      { ...sourceRankingBase, reference: 'b'.repeat(40), seeders: 20 },
    ],
    order: [
      ['b'.repeat(40), 1],
      ['a'.repeat(40), 1],
    ],
  },
  {
    name: 'reference tie break',
    candidates: [{ ...sourceRankingBase, reference: 'b'.repeat(40) }, sourceRankingBase],
    order: [
      ['a'.repeat(40), 1],
      ['b'.repeat(40), 1],
    ],
  },
  {
    name: 'indexer tie break',
    candidates: [{ ...sourceRankingBase, indexerId: 2 }, sourceRankingBase],
    order: [
      ['a'.repeat(40), 1],
      ['a'.repeat(40), 2],
    ],
  },
  {
    name: 'invalid scalar exclusion',
    candidates: [
      { ...sourceRankingBase, reference: 'invalid', seeders: 99 },
      { ...sourceRankingBase, indexerId: 0, seeders: 99 },
      { ...sourceRankingBase, expectedBytes: 0, seeders: 99 },
      sourceRankingBase,
    ],
    order: [['a'.repeat(40), 1]],
  },
])('tries supported candidates in deterministic order: $name', async (entry) => {
  const h = setup();
  const p = sourcePreparation(h);
  h.db.update(movieSourceSearches).set({ candidates: entry.candidates }).run();
  p.read.mockResolvedValue(undefined);
  expect((await p.service.prepare(h.targetId, 1)).state).toBe('unavailable');
  expect(p.read.mock.calls.map(([selected]) => [selected.reference, selected.indexerId])).toEqual(
    entry.order,
  );
  expect(p.read.mock.calls.every(([, canFetch]) => !canFetch())).toBe(true);
  expect(h.registerStopped).not.toHaveBeenCalled();
});

it('blocks new-source metadata after restart while another target has unresolved client dispatch', async () => {
  const h = setup();
  h.available(false);
  expect((await h.control.submit(h.request)).state).toBe('uncertain');
  const p = sourcePreparation(h);
  const other = h.targets.ensureMovie(2);
  h.preparation.resolveLocal(other, 'needs_preparation', new Date(h.time() + 1000));
  const token = p.sources.claim(2);
  if (typeof token !== 'string') throw new Error('Expected other search lease');
  p.sources.finish(2, token, 'sources_found', [
    { ...sourceRankingBase, reference: 'b'.repeat(40) },
  ]);
  expect(h.repository.canPrepare(other)).toBe(true);
  const freshRegistration = h.make();
  const fresh = new MovieSourcePreparation(
    p.sources,
    h.targets,
    h.repository,
    freshRegistration,
    p.read,
    h.logger,
  );
  expect(freshRegistration.canPrepareSource()).toBe(false);
  expect((await fresh.prepare(other, 2)).state).toBe('busy');
  expect(p.read).not.toHaveBeenCalled();
  expect(h.registerStopped).toHaveBeenCalledOnce();
});
