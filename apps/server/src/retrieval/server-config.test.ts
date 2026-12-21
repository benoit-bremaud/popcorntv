import { describe, expect, it } from 'vitest';
import { loadRetrievalConfig, parseRetrievalConfig } from './server-config.js';

it('requires explicit activation before accessing operator files', async () => {
  expect(await loadRetrievalConfig(undefined)).toBeNull();
  expect(await loadRetrievalConfig('0')).toBeNull();
  await expect(loadRetrievalConfig('true')).rejects.toThrow('Invalid RETRIEVAL_ENABLED');
});

it.each(['{', '{}', '{"credential":{"key":"private"}}'])(
  'rejects incomplete input without exposing values',
  (raw) => {
    expect(() => parseRetrievalConfig(raw)).toThrow(/^Invalid private retrieval configuration$/);
  },
);

describe('search credential (ADR-0049 amendment, D2)', () => {
  const control = { name: 'retrieval-control', key: 'a'.repeat(64), expiresAtMs: 1 };
  const search = { name: 'retrieval-search', key: 'b'.repeat(64), expiresAtMs: 1 };
  const base = {
    kind: 'popcorntv-server-retrieval-v1',
    socketPath: '/run/popcorntv-retrieval/control.sock',
    credential: control,
    searchCredential: search,
    client: {
      installationId: 'c'.repeat(16),
      clientId: 'd'.repeat(64),
      storageId: '6f1c2a4e-1b2d-4c3e-8f4a-5b6c7d8e9f01',
      namespaceId: 'net:[4026531840]',
    },
    cacheRoot: '/srv/retrieval/cache',
    quarantineRoot: '/srv/retrieval/quarantine',
    writerRoots: ['/srv/retrieval/cache'],
    ownerLimitBytes: 1024 ** 3,
    provisioningAllowanceBytes: 65536,
    allocation: {
      device: '2049',
      inode: '12',
      blockBytes: 4096,
      hardBytes: 1024 ** 3,
      maximumPayloadBytes: 1024 ** 2,
      generationOverheadBytes: 131072,
    },
    adultProfiles: [{ accountId: 'owner', profileId: 'adult', group: 'household' }],
    trackers: ['https://tracker.example/announce'],
    linkBytesPerSecond: 1000000,
  };
  const parse = (value: object) => () => parseRetrievalConfig(JSON.stringify(value));

  it('keeps the two named keys apart', () => {
    const config = parseRetrievalConfig(JSON.stringify(base));
    expect(config.credential).toEqual(control);
    expect(config.searchCredential).toEqual(search);
  });

  it('refuses a configuration without a search credential', () => {
    const rest = Object.fromEntries(
      Object.entries(base).filter(([field]) => field !== 'searchCredential'),
    );
    expect(parse(rest)).toThrow(/^Invalid private retrieval configuration$/);
  });

  it.each([
    ['the same name', { ...search, name: control.name }],
    ['the same key', { ...search, key: control.key }],
  ])('refuses a search credential sharing %s with control', (_case, searchCredential) => {
    expect(parse({ ...base, searchCredential })).toThrow(
      /^Invalid private retrieval configuration$/,
    );
  });

  it('refuses a malformed search key without echoing it', () => {
    const secret = 'Z'.repeat(64);
    expect(parse({ ...base, searchCredential: { ...search, key: secret } })).toThrow(
      /^Invalid private retrieval configuration$/,
    );
  });
});
