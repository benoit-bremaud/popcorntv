import { expect, it } from 'vitest';
import { movieReservation } from './physical-reservation.js';

const root = { device: '17', inode: '42', blockBytes: 4096 };
const files = { allocationRoot: () => root, provisioningAllowanceBytes: 4096 };
const profile = {
  ...root,
  storageId: 'volume',
  hardBytes: 32768,
  maximumPayloadBytes: 20480,
  generationOverheadBytes: 8192,
};
const plan = { storageId: 'volume', expectedBytes: 4097 };

it.each([
  [1, 12288],
  [4096, 12288],
  [4097, 16384],
  [20480, 28672],
])('reserves rounded payload and generation overhead for %i bytes', (expectedBytes, reserved) => {
  const calculate = movieReservation(files, 'volume', 65536, profile);
  expect(calculate({ ...plan, expectedBytes })).toBe(reserved);
});

it.each([
  { device: '18' },
  { inode: '43' },
  { blockBytes: 512 },
  { storageId: 'other' },
  { hardBytes: 65537 },
  { hardBytes: 32767 },
  { generationOverheadBytes: 0 },
  { generationOverheadBytes: 4097 },
  { maximumPayloadBytes: NaN },
])('rejects mismatched storage or invalid bounds %o', (override) => {
  expect(() => movieReservation(files, 'volume', 65536, { ...profile, ...override })).toThrow();
});

it('preserves shared-root headroom and refuses foreign, oversized or unsafe payloads', () => {
  const calculate = movieReservation(files, 'volume', 65536, {
    ...profile,
    maximumPayloadBytes: Number.MAX_SAFE_INTEGER,
  });
  for (const expectedBytes of [
    0,
    -1,
    1.5,
    20481,
    Number.MAX_SAFE_INTEGER,
    Number.MAX_SAFE_INTEGER + 1,
  ])
    expect(() => calculate({ ...plan, expectedBytes })).toThrow();
  expect(() => calculate({ ...plan, storageId: 'other' })).toThrow();
  expect(() =>
    movieReservation(files, 'volume', 65536, { ...profile, maximumPayloadBytes: 4096 })(plan),
  ).toThrow();
});
