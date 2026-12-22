import type { CacheFiles } from './cache-files.js';
import { DEFAULT_CACHE_LIMIT_BYTES } from './cache-policy.js';
import type { RegistrationPlan } from './registration-repository.js';

/** Operator measurements for a dedicated volume. No deployment defaults. */
export interface MovieAllocationProfile {
  readonly storageId: string;
  readonly device: string;
  readonly inode: string;
  readonly blockBytes: number;
  readonly hardBytes: number;
  readonly maximumPayloadBytes: number;
  /** Worst case beyond rounded payload, including owned directory and extent metadata. */
  readonly generationOverheadBytes: number;
}

function positive(value: number): bigint {
  if (!Number.isSafeInteger(value) || value < 1)
    throw new RangeError('Invalid physical reservation');
  return BigInt(value);
}

/** Shared-root growth remains a separate transactional provisioning check. */
export function movieReservation(
  files: Pick<CacheFiles, 'allocationRoot' | 'provisioningAllowanceBytes'>,
  storageId: string,
  ownerLimitBytes: number,
  profile: MovieAllocationProfile,
) {
  const { device, inode, blockBytes, hardBytes, maximumPayloadBytes, generationOverheadBytes } =
    profile;
  const block = positive(blockBytes);
  const overhead = positive(generationOverheadBytes);
  const hard = positive(hardBytes);
  const maximum = positive(maximumPayloadBytes);
  const allowance = positive(files.provisioningAllowanceBytes);
  const root = files.allocationRoot();
  if (
    !storageId ||
    profile.storageId !== storageId ||
    device !== root.device ||
    inode !== root.inode ||
    blockBytes !== root.blockBytes ||
    hard > positive(ownerLimitBytes) ||
    ownerLimitBytes > DEFAULT_CACHE_LIMIT_BYTES ||
    hard % 1024n !== 0n ||
    overhead % block !== 0n ||
    overhead < allowance
  )
    throw new Error('Unqualified cache allocation profile');

  return (plan: Pick<RegistrationPlan, 'storageId' | 'expectedBytes'>): number => {
    const payload = positive(plan.expectedBytes);
    const reserved = ((payload + block - 1n) / block) * block + overhead;
    if (plan.storageId !== storageId || payload > maximum || reserved + allowance > hard)
      throw new RangeError('Physical reservation outside qualified limits');
    return Number(reserved);
  };
}
