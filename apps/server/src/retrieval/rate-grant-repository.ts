import { randomUUID } from 'node:crypto';
import { eq } from 'drizzle-orm';
import type { AppDatabase } from '../db/index.js';
import {
  preparationAttempts,
  retrievalCacheGenerations,
  retrievalCacheRuntime,
  retrievalRateGrants,
} from '../db/schema.js';
import type { CacheGeneration } from './cache-repository.js';
import type { QbittorrentObservation } from './qbittorrent-control.js';
import type { SchedulerControl } from './scheduler.js';

const MAX_LIFETIME = 30_000;

/** Durable scheduler intent; it supplies no physical, VPN, native process or source qualification. */
export class RateGrantRepository {
  constructor(
    private readonly db: AppDatabase,
    private readonly authorizedDemand: (targetId: string) => boolean,
    private readonly ceiling: number,
    private readonly now: () => number = Date.now,
  ) {
    if (!Number.isSafeInteger(ceiling) || ceiling < 1 || ceiling > 2_147_483_647)
      throw new RangeError('Invalid native rate ceiling');
  }

  private time(): number {
    const stamp = this.now();
    if (!Number.isSafeInteger(stamp) || stamp < 0 || stamp > Number.MAX_SAFE_INTEGER - MAX_LIFETIME)
      throw new RangeError('Invalid rate grant clock');
    return stamp;
  }

  private owned(row: CacheGeneration, targetId: string): string | undefined {
    const current = this.db
      .select()
      .from(retrievalCacheGenerations)
      .where(eq(retrievalCacheGenerations.id, row.id))
      .get();
    const epoch = this.db
      .select()
      .from(retrievalCacheRuntime)
      .where(eq(retrievalCacheRuntime.id, 1))
      .get()?.epoch;
    const attempt = this.db
      .select()
      .from(preparationAttempts)
      .where(eq(preparationAttempts.id, row.attemptId))
      .get();
    if (
      !epoch ||
      !current?.cacheObject ||
      current.reconciledEpoch !== epoch ||
      row.reconciledEpoch !== epoch ||
      !row.cacheObject ||
      attempt?.state !== 'accepted' ||
      attempt.backend !== 'qbittorrent' ||
      attempt.targetId !== targetId ||
      attempt.upstreamReference !== row.upstreamReference ||
      current.backend !== 'qbittorrent' ||
      (
        [
          'attemptId',
          'backend',
          'upstreamReference',
          'sourceId',
          'layoutFingerprint',
          'expectedBytes',
        ] as const
      ).some((key) => current[key] !== row[key]) ||
      (['device', 'inode', 'birthtimeNs', 'directoryInode', 'directoryBirthtimeNs'] as const).some(
        (key) => current.cacheObject?.[key] !== row.cacheObject?.[key],
      )
    )
      return undefined;
    return epoch;
  }

  private matches(row: CacheGeneration, observation: QbittorrentObservation): boolean {
    const binding = observation.binding;
    return (
      binding.generationId === row.id &&
      binding.attemptId === row.attemptId &&
      binding.backend === row.backend &&
      binding.upstreamReference === row.upstreamReference &&
      binding.sourceId === row.sourceId &&
      binding.expectedBytes === row.expectedBytes &&
      binding.layoutFingerprint === row.layoutFingerprint &&
      Number.isSafeInteger(observation.observedAtMs) &&
      observation.observedAtMs >= 0 &&
      observation.observedAtMs <= this.time() &&
      this.time() - observation.observedAtMs <= 5000
    );
  }

  /** Retain the actual previous cap until exact native reduction readback has settled. */
  publish(
    row: CacheGeneration,
    control: SchedulerControl,
    previous: QbittorrentObservation,
  ): boolean {
    return this.db.transaction(
      () => {
        const stamp = this.time();
        const epoch = this.owned(row, control.targetId);
        const wanted = control.running ? control.downloadLimitBytesPerSecond : 0;
        if (
          !epoch ||
          !this.matches(row, previous) ||
          !Number.isSafeInteger(wanted) ||
          wanted < 0 ||
          wanted > this.ceiling ||
          (control.running && (wanted === 0 || !this.authorizedDemand(control.targetId))) ||
          (previous.phase === 'running' && previous.downloadLimitBytesPerSecond === 0)
        )
          return false;
        const old = this.db
          .select()
          .from(retrievalRateGrants)
          .where(eq(retrievalRateGrants.generationId, row.id))
          .get();
        if (old && (old.epoch !== epoch || old.targetId !== control.targetId)) return false;
        const maximum = Math.max(
          wanted,
          previous.phase === 'running' ? previous.downloadLimitBytesPerSecond : 0,
          old?.maximumRate ?? 0,
        );
        const others = this.db
          .select()
          .from(retrievalRateGrants)
          .all()
          .filter((grant) => grant.generationId !== row.id);
        if (
          wanted > 0 &&
          others.some(
            (grant) =>
              grant.state !== 'confirmed' ||
              (grant.maximumRate > 0 && (grant.epoch !== epoch || grant.expiresAtMs <= stamp)),
          )
        )
          return false;
        if (maximum + others.reduce((sum, grant) => sum + grant.maximumRate, 0) > this.ceiling)
          return false;
        const values = {
          generationId: row.id,
          targetId: control.targetId,
          epoch,
          token: randomUUID(),
          issuedAtMs: stamp,
          expiresAtMs: stamp + MAX_LIFETIME,
          maximumRate: maximum,
          wantedRate: wanted,
          state: 'pending' as const,
        };
        this.db
          .insert(retrievalRateGrants)
          .values(values)
          .onConflictDoUpdate({ target: retrievalRateGrants.generationId, set: values })
          .run();
        return true;
      },
      { behavior: 'immediate' },
    );
  }

  /** Records actual paused/running readback; acknowledgement alone never renews authorization. */
  settle(
    row: CacheGeneration,
    control: SchedulerControl,
    observation: QbittorrentObservation,
  ): boolean {
    return this.db.transaction(
      () => {
        const stamp = this.time();
        const epoch = this.owned(row, control.targetId);
        const pending = this.db
          .select()
          .from(retrievalRateGrants)
          .where(eq(retrievalRateGrants.generationId, row.id))
          .get();
        const wanted = control.running ? control.downloadLimitBytesPerSecond : 0;
        if (
          epoch &&
          wanted === 0 &&
          this.matches(row, observation) &&
          observation.phase === 'paused'
        ) {
          if (pending && (pending.epoch !== epoch || pending.targetId !== control.targetId))
            return false;
          this.db
            .delete(retrievalRateGrants)
            .where(eq(retrievalRateGrants.generationId, row.id))
            .run();
          return true;
        }
        if (
          !epoch ||
          pending?.epoch !== epoch ||
          pending.targetId !== control.targetId ||
          pending.state !== 'pending' ||
          pending.wantedRate !== wanted ||
          pending.expiresAtMs <= stamp ||
          !this.matches(row, observation) ||
          (control.running
            ? observation.phase !== 'running' || observation.downloadLimitBytesPerSecond !== wanted
            : observation.phase !== 'paused')
        )
          return false;
        this.db
          .update(retrievalRateGrants)
          .set({ state: 'confirmed', maximumRate: wanted })
          .where(eq(retrievalRateGrants.generationId, row.id))
          .run();
        return true;
      },
      { behavior: 'immediate' },
    );
  }

  /** A previous epoch permits only a stop. Its reservation stays charged until paused readback. */
  previousGrant(row: CacheGeneration, targetId: string): string | undefined {
    const epoch = this.owned(row, targetId);
    const grant = this.db
      .select()
      .from(retrievalRateGrants)
      .where(eq(retrievalRateGrants.generationId, row.id))
      .get();
    if (!epoch || (grant && grant.targetId !== targetId))
      throw new Error('Recovery grant identity changed');
    return grant && grant.epoch !== epoch ? grant.token : undefined;
  }

  /** Only a matching prior-epoch token and fresh paused readback can settle an interrupted write. */
  reconcilePaused(
    row: CacheGeneration,
    targetId: string,
    observation: QbittorrentObservation,
    previousToken?: string,
  ): boolean {
    return this.db.transaction(
      () => {
        const grant = this.db
          .select()
          .from(retrievalRateGrants)
          .where(eq(retrievalRateGrants.generationId, row.id))
          .get();
        if (!grant) return previousToken === undefined;
        const epoch = this.owned(row, targetId);
        if (
          !epoch ||
          (previousToken === undefined
            ? grant.epoch !== epoch || grant.state !== 'confirmed'
            : grant.epoch === epoch ||
              grant.token !== previousToken ||
              !['confirmed', 'pending'].includes(grant.state)) ||
          grant.targetId !== targetId ||
          observation.phase !== 'paused' ||
          !this.matches(row, observation)
        )
          return false;
        this.db
          .delete(retrievalRateGrants)
          .where(eq(retrievalRateGrants.generationId, row.id))
          .run();
        return true;
      },
      { behavior: 'immediate' },
    );
  }

  /** Renew only a complete reconciled stable plan; expired or uncertain work needs fresh native IO. */
  renew(
    entries: readonly { readonly row: CacheGeneration; readonly control: SchedulerControl }[],
  ): boolean {
    return this.db.transaction(
      () => {
        const stamp = this.time();
        const grants = this.db.select().from(retrievalRateGrants).all();
        const ids = new Set(entries.map(({ row }) => row.id));
        if (
          ids.size !== entries.length ||
          entries.length > 512 ||
          grants.some((grant) => !ids.has(grant.generationId) && grant.maximumRate > 0) ||
          grants.reduce((sum, grant) => sum + grant.maximumRate, 0) > this.ceiling
        )
          return false;
        for (const { row, control } of entries) {
          const grant = grants.find((item) => item.generationId === row.id);
          const epoch = this.owned(row, control.targetId);
          if (
            !grant ||
            !epoch ||
            grant.epoch !== epoch ||
            grant.targetId !== control.targetId ||
            grant.state !== 'confirmed' ||
            grant.expiresAtMs <= stamp ||
            !control.running ||
            grant.wantedRate !== control.downloadLimitBytesPerSecond ||
            grant.maximumRate !== grant.wantedRate ||
            !this.authorizedDemand(control.targetId)
          )
            return false;
        }
        for (const { row } of entries)
          this.db
            .update(retrievalRateGrants)
            .set({ token: randomUUID(), issuedAtMs: stamp, expiresAtMs: stamp + MAX_LIFETIME })
            .where(eq(retrievalRateGrants.generationId, row.id))
            .run();
        return true;
      },
      { behavior: 'immediate' },
    );
  }
}
