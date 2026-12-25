import { constants } from 'node:fs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { loadRetrievalConfig, parseRetrievalConfig, readRetrievalConfig } from './server-config.js';

// Filesystem boundary: the operator files are never read from the real /etc.
const fs = vi.hoisted(() => ({ lstat: vi.fn(), open: vi.fn() }));
vi.mock('node:fs/promises', () => fs);

afterEach(() => {
  vi.restoreAllMocks();
  fs.lstat.mockReset();
  fs.open.mockReset();
});

it('requires explicit activation before accessing operator files', async () => {
  const disabled = { config: null, search: null, off: null };
  expect(await loadRetrievalConfig(undefined)).toEqual(disabled);
  expect(await loadRetrievalConfig('0')).toEqual(disabled);
  await expect(loadRetrievalConfig('true')).rejects.toThrow('Invalid RETRIEVAL_ENABLED');
  expect(fs.lstat).not.toHaveBeenCalled();
});

describe('an enabled retrieval without a usable file (#579)', () => {
  const missing = Object.assign(new Error('ENOENT: /etc/popcorntv'), { code: 'ENOENT' });
  const directory = { isDirectory: () => true, uid: 0, mode: 0o040755 };

  it('reports a missing directory', async () => {
    fs.lstat.mockRejectedValue(missing);
    expect(await loadRetrievalConfig('1')).toEqual({
      config: null,
      search: null,
      off: 'configuration_missing',
    });
  });

  it('reports a file that a closed session has removed', async () => {
    fs.lstat.mockResolvedValue(directory);
    fs.open.mockRejectedValue(missing);
    expect(await loadRetrievalConfig('1')).toEqual({
      config: null,
      search: null,
      off: 'configuration_missing',
    });
  });

  it.each([
    ['an unsafe directory', () => fs.lstat.mockResolvedValue({ ...directory, uid: 1000 })],
    [
      'a file that cannot be read',
      () => {
        fs.lstat.mockResolvedValue(directory);
        fs.open.mockRejectedValue(Object.assign(new Error('EACCES'), { code: 'EACCES' }));
      },
    ],
  ])('reports %s as refused, not as missing', async (_case, arrange) => {
    arrange();
    expect(await loadRetrievalConfig('1')).toEqual({
      config: null,
      search: null,
      off: 'configuration_refused',
    });
  });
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

  it('accepts the containers of closed sessions, and never the running client', () => {
    const closed = (list: unknown) => ({ ...base, closedContainers: list });
    const full = Array.from({ length: 192 }, () => 'e'.repeat(64));
    expect(parseRetrievalConfig(JSON.stringify(closed(full))).closedContainers).toEqual(full);
    expect(parseRetrievalConfig(JSON.stringify(base)).closedContainers).toBeUndefined();
    for (const wrong of [[...full, 'e'.repeat(64)], ['short'], [base.client.clientId], 'all'])
      expect(parse(closed(wrong))).toThrow(/^Invalid private retrieval configuration$/);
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

describe('parseRetrievalConfig schema', () => {
  const credential = { name: 'retrieval-control', key: 'a'.repeat(64), expiresAtMs: 1 };
  const valid = {
    kind: 'popcorntv-server-retrieval-v1',
    socketPath: '/run/popcorntv-retrieval/control.sock',
    credential,
    searchCredential: { name: 'retrieval-search', key: 'b'.repeat(64), expiresAtMs: 1 },
    client: {
      installationId: 'c'.repeat(16),
      clientId: 'd'.repeat(64),
      storageId: '6f1c2a4e-1b2d-4c3e-8f4a-5b6c7d8e9f01',
      namespaceId: 'net:[4026531840]',
    },
    cacheRoot: '/srv/retrieval/cache',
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
  const archive = {
    tmdbId: 603,
    imdbId: 'tt0133093',
    indexerId: 7,
    identifier: 'the-matrix.1999',
    searchTitle: 'The Matrix',
    infoHash: 'e'.repeat(40),
    payloadBytes: 1024,
    filename: 'The Matrix 1999.mp4',
  };
  const refused = /^Invalid private retrieval configuration$/;
  const parse = (value: unknown) => parseRetrievalConfig(JSON.stringify(value));
  const clone = () => structuredClone(valid) as Record<string, unknown>;
  const withField = (field: string, value: unknown) => ({ ...clone(), [field]: value });
  const withArchive = (patch: object) => ({ ...clone(), archiveMovie: { ...archive, ...patch } });

  it('accepts the minimal configuration without an archive pin', () => {
    expect(parse(valid).archiveMovie).toBeUndefined();
  });

  it('accepts a complete archive pin and keeps it', () => {
    expect(parse(withArchive({})).archiveMovie).toEqual(archive);
  });

  it('accepts several distinct profiles and the guest group', () => {
    const adultProfiles = [
      { accountId: 'owner', profileId: 'adult', group: 'household' },
      { accountId: 'owner', profileId: 'other', group: 'guest' },
      { accountId: 'friend', profileId: 'adult', group: 'guest' },
    ];
    expect(parse(withField('adultProfiles', adultProfiles)).adultProfiles).toHaveLength(3);
  });

  it('accepts the smallest usable link rate and the 32-bit ceiling', () => {
    expect(parse(withField('linkBytesPerSecond', 2)).linkBytesPerSecond).toBe(2);
    expect(parse(withField('linkBytesPerSecond', 2147483647)).linkBytesPerSecond).toBe(2147483647);
  });

  it('accepts http, https and udp trackers', () => {
    const trackers = ['http://a.example/announce', 'udp://b.example:6969', 'https://c.example/x'];
    expect(parse(withField('trackers', trackers)).trackers).toEqual(trackers);
  });

  it.each([
    ['an unknown top-level key', { ...valid, extra: 1 }],
    ['a wrong kind', withField('kind', 'other')],
    ['a missing kind', Object.fromEntries(Object.entries(valid).filter(([k]) => k !== 'kind'))],
    ['a relative socket path', withField('socketPath', 'control.sock')],
    ['a non-normalised path', withField('cacheRoot', '/srv/retrieval/../cache')],
    ['a trailing slash path', withField('cacheRoot', '/srv/retrieval/cache/')],
    ['a doubled slash path', withField('socketPath', '/srv//control.sock')],
    ['a path with a NUL byte', withField('cacheRoot', '/srv/cache\0x')],
    ['an over-long path', withField('cacheRoot', '/' + 'a'.repeat(4096))],
    ['no writer root', withField('writerRoots', [])],
    ['a legacy quarantine path', withField('quarantineRoot', '/srv/retrieval/quarantine')],
    ['a null quarantine path', withField('quarantineRoot', null)],
    ['a different writer root', withField('writerRoots', ['/srv/other'])],
    ['an extra writer root', withField('writerRoots', [valid.cacheRoot, '/srv/other'])],
    ['a duplicate writer root', withField('writerRoots', [valid.cacheRoot, valid.cacheRoot])],
    ['a relative writer root', withField('writerRoots', ['w'])],
    ['a zero owner limit', withField('ownerLimitBytes', 0)],
    ['a fractional owner limit', withField('ownerLimitBytes', 1.5)],
    ['a negative allowance', withField('provisioningAllowanceBytes', -1)],
    ['a string allowance', withField('provisioningAllowanceBytes', '65536')],
    ['no adult profile', withField('adultProfiles', [])],
    [
      '129 adult profiles',
      withField(
        'adultProfiles',
        Array.from({ length: 129 }, (_, i) => ({
          accountId: 'a',
          profileId: 'p' + i,
          group: 'guest',
        })),
      ),
    ],
    [
      'an unknown profile group',
      withField('adultProfiles', [{ accountId: 'a', profileId: 'p', group: 'child' }]),
    ],
    [
      'a profile id with a slash',
      withField('adultProfiles', [{ accountId: 'a/b', profileId: 'p', group: 'guest' }]),
    ],
    [
      'an over-long profile id',
      withField('adultProfiles', [{ accountId: 'a', profileId: 'p'.repeat(129), group: 'guest' }]),
    ],
    [
      'a duplicated profile pair',
      withField('adultProfiles', [
        { accountId: 'a', profileId: 'p', group: 'guest' },
        { accountId: 'a', profileId: 'p', group: 'household' },
      ]),
    ],
    ['no tracker', withField('trackers', [])],
    ['33 trackers', withField('trackers', Array(33).fill('https://t.example/a'))],
    ['an over-long tracker', withField('trackers', ['https://t.example/'.padEnd(2049, 'a')])],
    ['a link rate of 1', withField('linkBytesPerSecond', 1)],
    ['a link rate above 32 bits', withField('linkBytesPerSecond', 2147483648)],
    ['a credential with a bad name', withField('credential', { ...credential, name: 'Bad Name' })],
    ['a credential with an extra key', withField('credential', { ...credential, extra: 1 })],
    ['a credential without expiry', withField('credential', { name: 'x', key: 'a'.repeat(64) })],
    [
      'an uppercase credential key',
      withField('credential', { ...credential, key: 'A'.repeat(64) }),
    ],
    ['a short client id', { ...valid, client: { ...valid.client, clientId: 'd'.repeat(63) } }],
    ['a bad installation id', { ...valid, client: { ...valid.client, installationId: 'zz' } }],
    ['a bad storage uuid', { ...valid, client: { ...valid.client, storageId: 'not-a-uuid' } }],
    [
      'a 21-digit namespace id',
      { ...valid, client: { ...valid.client, namespaceId: 'net:[' + '9'.repeat(21) + ']' } },
    ],
    ['a bad namespace id', { ...valid, client: { ...valid.client, namespaceId: 'net:[0]' } }],
    [
      'a zero-led allocation device',
      { ...valid, allocation: { ...valid.allocation, device: '0' } },
    ],
    ['a signed allocation inode', { ...valid, allocation: { ...valid.allocation, inode: '-1' } }],
    [
      'a 21-digit allocation device',
      { ...valid, allocation: { ...valid.allocation, device: '1'.repeat(21) } },
    ],
    ['a zero block size', { ...valid, allocation: { ...valid.allocation, blockBytes: 0 } }],
    ['an unknown allocation key', { ...valid, allocation: { ...valid.allocation, extra: 1 } }],
    ['a non-HTTP tracker scheme', withField('trackers', ['ftp://t.example/a'])],
    ['an unparsable tracker', withField('trackers', ['not a url'])],
    ['a tracker with credentials', withField('trackers', ['https://u:p@t.example/a'])],
    ['a tracker with a fragment', withField('trackers', ['https://t.example/a#x'])],
    ['an empty tracker', withField('trackers', [''])],
    ['a tracker with a control char', withField('trackers', ['https://t.example/\u0001'])],
    ['an archive tmdb id of 0', withArchive({ tmdbId: 0 })],
    ['an archive tmdb id above 32 bits', withArchive({ tmdbId: 2147483648 })],
    ['an archive imdb id too short', withArchive({ imdbId: 'tt123456' })],
    ['an archive imdb id without prefix', withArchive({ imdbId: '0133093' })],
    ['an archive identifier with a slash', withArchive({ identifier: 'a/b' })],
    ['an archive identifier starting with a dot', withArchive({ identifier: '.hidden' })],
    ['a blank archive search title', withArchive({ searchTitle: '   ' })],
    ['an over-long archive search title', withArchive({ searchTitle: 'a'.repeat(257) })],
    ['an uppercase archive info hash', withArchive({ infoHash: 'E'.repeat(40) })],
    ['a short archive info hash', withArchive({ infoHash: 'e'.repeat(39) })],
    ['an archive payload of 0', withArchive({ payloadBytes: 0 })],
    ['an archive file that is not mp4', withArchive({ filename: 'movie.mkv' })],
    ['an archive file with a path', withArchive({ filename: '../movie.mp4' })],
    ['an archive with an extra key', withArchive({ extra: 1 })],
  ])('refuses %s', (_case, value) => {
    expect(() => parse(value)).toThrow(refused);
  });

  it('does not echo rejected values in the error', () => {
    const secret = 'S3CRET/../path';
    try {
      parse(withField('cacheRoot', secret));
      expect.unreachable();
    } catch (error) {
      expect(String(error)).not.toContain('S3CRET');
    }
  });

  it('trims the archive search title', () => {
    expect(parse(withArchive({ searchTitle: '  The Matrix  ' })).archiveMovie?.searchTitle).toBe(
      'The Matrix',
    );
  });
});

describe('readRetrievalConfig operator file checks', () => {
  const body = JSON.stringify({
    kind: 'popcorntv-server-retrieval-v1',
    socketPath: '/run/popcorntv-retrieval/control.sock',
    credential: { name: 'retrieval-control', key: 'a'.repeat(64), expiresAtMs: 1 },
    searchCredential: { name: 'retrieval-search', key: 'b'.repeat(64), expiresAtMs: 1 },
    client: {
      installationId: 'c'.repeat(16),
      clientId: 'd'.repeat(64),
      storageId: '6f1c2a4e-1b2d-4c3e-8f4a-5b6c7d8e9f01',
      namespaceId: 'net:[4026531840]',
    },
    cacheRoot: '/srv/retrieval/cache',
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
  });
  const safeDirectory = {
    isDirectory: () => true,
    uid: 0,
    mode: 0o040755,
  };
  const safeStat = (size: number) => ({
    isFile: () => true,
    uid: 0,
    gid: 1000,
    mode: 0o100440,
    nlink: 1,
    size,
    ctimeMs: 10,
  });

  function arrange(
    options: {
      info?: Partial<ReturnType<typeof safeStat>>;
      after?: Partial<ReturnType<typeof safeStat>>;
      content?: string;
      bytesRead?: number;
    } = {},
  ) {
    const content = Buffer.from(options.content ?? body);
    const info = { ...safeStat(content.length), ...options.info };
    const after = { ...info, ...options.after };
    const handle = {
      stat: vi.fn().mockResolvedValueOnce(info).mockResolvedValueOnce(after),
      read: vi.fn(async (buffer: Buffer) => {
        content.copy(buffer);
        return { bytesRead: options.bytesRead ?? content.length };
      }),
      close: vi.fn().mockResolvedValue(undefined),
    };
    fs.lstat.mockResolvedValue(safeDirectory);
    fs.open.mockResolvedValue(handle);
    return handle;
  }

  it('reads and parses a root-owned, group-readable regular file', async () => {
    const handle = arrange();
    const config = await readRetrievalConfig();
    expect(config.kind).toBe('popcorntv-server-retrieval-v1');
    expect(fs.lstat.mock.calls.map(([name]) => name)).toEqual(['/', '/etc', '/etc/popcorntv']);
    expect(fs.open).toHaveBeenCalledWith(
      '/etc/popcorntv/retrieval-server.json',
      constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
    );
    expect(handle.close).toHaveBeenCalledTimes(1);
  });

  const DAY = 86_400_000;
  const withSearchExpiry = (expiresAtMs: number, patch: object = {}) => {
    const value = JSON.parse(body) as { searchCredential: object };
    return JSON.stringify({
      ...value,
      searchCredential: { ...value.searchCredential, expiresAtMs },
      ...patch,
    });
  };

  it('gives the configuration and its search relay when both are usable', async () => {
    arrange({ content: withSearchExpiry(Date.now() + DAY) });
    const loaded = await loadRetrievalConfig('1');
    expect(loaded.off).toBeNull();
    expect(loaded.config?.kind).toBe('popcorntv-server-retrieval-v1');
    expect(loaded.search).not.toBeNull();
  });

  it.each([
    ['has expired', () => withSearchExpiry(Date.now() - 1)],
    ['lasts more than 90 days', () => withSearchExpiry(Date.now() + 91 * DAY)],
    [
      'has a socket path that is too long',
      () => withSearchExpiry(Date.now() + DAY, { socketPath: `/${'a'.repeat(100)}/control.sock` }),
    ],
  ])('keeps the library when the search access %s (#579)', async (_case, content) => {
    arrange({ content: content() });
    expect(await loadRetrievalConfig('1')).toEqual({
      config: null,
      search: null,
      off: 'configuration_refused',
    });
  });

  it.each([
    ['not a directory', { ...safeDirectory, isDirectory: () => false }],
    ['not owned by root', { ...safeDirectory, uid: 1000 }],
    ['group-writable', { ...safeDirectory, mode: 0o040775 }],
    ['world-writable', { ...safeDirectory, mode: 0o040757 }],
  ])('refuses a configuration directory that is %s', async (_case, directory) => {
    fs.lstat.mockResolvedValue(directory);
    await expect(readRetrievalConfig()).rejects.toThrow('Unsafe retrieval configuration directory');
    expect(fs.open).not.toHaveBeenCalled();
  });

  it('checks every ancestor, not only the last directory', async () => {
    fs.lstat
      .mockResolvedValueOnce({ ...safeDirectory, mode: 0o040777 })
      .mockResolvedValue(safeDirectory);
    await expect(readRetrievalConfig()).rejects.toThrow('Unsafe retrieval configuration directory');
    expect(fs.lstat).toHaveBeenCalledTimes(1);
  });

  it('propagates a missing directory', async () => {
    fs.lstat.mockRejectedValue(new Error('ENOENT'));
    await expect(readRetrievalConfig()).rejects.toThrow('ENOENT');
  });

  it('propagates a symlinked file refusal from open', async () => {
    fs.lstat.mockResolvedValue(safeDirectory);
    fs.open.mockRejectedValue(new Error('ELOOP'));
    await expect(readRetrievalConfig()).rejects.toThrow('ELOOP');
  });

  it.each([
    ['not a regular file', { isFile: () => false }],
    ['not owned by root', { uid: 1000 }],
    ['not in group 1000', { gid: 0 }],
    ['group-writable', { mode: 0o100460 }],
    ['world-readable', { mode: 0o100444 }],
    ['owner-writable', { mode: 0o100640 }],
    ['setuid', { mode: 0o104440 }],
    ['hard-linked', { nlink: 2 }],
    ['empty', { size: 0 }],
    ['larger than 64 KiB', { size: 65537 }],
  ])('refuses a file that is %s and closes it', async (_case, info) => {
    const handle = arrange({ info });
    await expect(readRetrievalConfig()).rejects.toThrow(/^Unsafe retrieval configuration$/);
    expect(handle.read).not.toHaveBeenCalled();
    expect(handle.close).toHaveBeenCalledTimes(1);
  });

  it('accepts a file of exactly 64 KiB up to the parser', async () => {
    const handle = arrange({ info: { size: 65536 }, bytesRead: 65536, content: 'x'.repeat(65536) });
    await expect(readRetrievalConfig()).rejects.toThrow(
      /^Invalid private retrieval configuration$/,
    );
    expect(handle.read).toHaveBeenCalledTimes(1);
  });

  it('refuses a file that grew between stat and read', async () => {
    const handle = arrange({ info: { size: 5 } });
    await expect(readRetrievalConfig()).rejects.toThrow('Retrieval configuration changed');
    expect(handle.close).toHaveBeenCalledTimes(1);
  });

  it('refuses a short read', async () => {
    arrange({ bytesRead: 10 });
    await expect(readRetrievalConfig()).rejects.toThrow('Retrieval configuration changed');
  });

  it('refuses a file whose change time moved during the read', async () => {
    arrange({ after: { ctimeMs: 11 } });
    await expect(readRetrievalConfig()).rejects.toThrow('Retrieval configuration changed');
  });

  it('closes the handle and hides the content when the file is not valid JSON', async () => {
    const handle = arrange({ content: '{"credential":{"key":"private"}' });
    await expect(readRetrievalConfig()).rejects.toThrow(
      /^Invalid private retrieval configuration$/,
    );
    expect(handle.close).toHaveBeenCalledTimes(1);
  });
});
