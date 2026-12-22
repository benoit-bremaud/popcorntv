import { createHash, randomUUID } from 'node:crypto';
import { afterEach, expect, it, vi } from 'vitest';
import { QbittorrentControl, observeQbittorrentTransfer } from './qbittorrent-control.js';
import type {
  QbittorrentBinding,
  QbittorrentClientIdentity,
  QbittorrentSnapshot,
  QbittorrentControlTransport,
} from './qbittorrent-control.js';
import { fingerprintPreparationLayout } from './verified-ranges.js';

const layout = {
  fileSize: 8,
  pieceSize: 4,
  pieceHashes: ['abcd', 'efgh'].map((part) => createHash('sha1').update(part).digest('hex')),
};
const client: QbittorrentClientIdentity = {
  installationId: 'private-installation',
  clientId: 'immutable-client',
  namespaceId: 'owned-namespace',
  storageId: 'owned-volume',
};
const bindings = (): QbittorrentBinding => ({
  generationId: randomUUID(),
  attemptId: randomUUID(),
  backend: 'qbittorrent',
  upstreamReference: 'a'.repeat(40),
  sourceId: 'private-source',
  expectedBytes: 8,
  layoutFingerprint: fingerprintPreparationLayout(layout),
});
const opened: QbittorrentControl[] = [];
afterEach(async () => {
  for (const control of opened.splice(0)) await control.drain();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function fixture() {
  const binding = bindings();
  let now = 1_000_000;
  const info: Record<string, unknown> = {
    hash: binding.upstreamReference,
    infohash_v1: binding.upstreamReference,
    infohash_v2: '',
    has_metadata: true,
    content_path: `/data/${binding.generationId}/payload`,
    save_path: `/data/${binding.generationId}/`,
    tags: `pctv-attempt-${binding.attemptId}`,
    auto_tmm: false,
    force_start: false,
    seq_dl: true,
    total_size: 8,
    state: 'stoppedDL',
    dl_limit: -1,
  };
  const props: Record<string, unknown> = {
    save_path: `/data/${binding.generationId}/`,
    total_size: 8,
    piece_size: 4,
    dl_limit: -1,
  };
  let raw: QbittorrentSnapshot = {
    authority: { ...client, observedAtMs: now, vpnReady: true, ratePolicyEnforced: true },
    info: [info],
    properties: props,
    files: [{ index: 0, name: 'payload', size: 8 }],
    pieceHashes: layout.pieceHashes,
    pieceStates: [2, 0],
  };
  const read = vi.fn<QbittorrentControlTransport['read']>(async () => raw);
  const post = vi.fn<QbittorrentControlTransport['post']>(async (command) => {
    expect(Object.isFrozen(command)).toBe(true);
    expect(Object.isFrozen(command.fields)).toBe(true);
    expect(command.fields.hashes).toBe(binding.upstreamReference);
    expect(command.binding).toEqual(binding);
    expect(command.client).toEqual(client);
    if (command.path.endsWith('/stop')) info['state'] = 'stoppedDL';
    if (command.path.endsWith('/start')) info['state'] = 'downloading';
    if (command.path.endsWith('/setDownloadLimit')) {
      info['dl_limit'] = Number(command.fields.limit);
      props['dl_limit'] = Number(command.fields.limit);
    }
  });
  const logger = { warn: vi.fn() };
  const wait = vi.fn(async (_ms: number, signal: AbortSignal) => {
    signal.throwIfAborted();
  });
  const control = new QbittorrentControl({ read, post }, client, logger, () => now, wait, 100);
  opened.push(control);
  return {
    binding,
    info,
    props,
    read,
    post,
    control,
    logger,
    wait,
    snapshot: () => raw,
    change: (fields: Partial<QbittorrentSnapshot>) => {
      raw = { ...raw, ...fields };
    },
    advance: (amount: number) => {
      now += amount;
    },
  };
}

it('observes exact owned layout and treats piece telemetry only as hints', async () => {
  const h = fixture();
  const observed = observeQbittorrentTransfer(h.binding, client, h.snapshot(), 1_000_000);
  expect(observed).toMatchObject({
    phase: 'paused',
    downloadLimitBytesPerSecond: 0,
    completedPieces: [0],
  });
  expect(observed?.layout).toEqual(layout);
  expect(Object.isFrozen(observed?.layout.pieceHashes)).toBe(true);
  expect(h.post).not.toHaveBeenCalled();
});

it.each([
  { content_path: '/media/foreign.mp4' },
  { tags: 'foreign' },
  { tags: 'pctv-attempt-other' },
  { infohash_v2: 'v2-hash' },
  { has_metadata: false },
  { force_start: true },
  { auto_tmm: true },
  { state: 'moving' },
  { state: 'checkingResumeData' },
  { total_size: 9 },
])('refuses foreign or unsupported job evidence without writes (case %#)', async (change) => {
  const h = fixture();
  Object.assign(h.info, change);
  expect(
    (await h.control.apply(h.binding, { running: true, downloadLimitBytesPerSecond: 2048 })).state,
  ).toBe('unavailable');
  expect(h.post).not.toHaveBeenCalled();
});

it('rejects stale/replaced client authority, multiple files, bad piece data and metadata mismatch', async () => {
  const changes: Partial<QbittorrentSnapshot>[] = [
    {
      authority: {
        ...client,
        clientId: 'other',
        observedAtMs: 1_000_000,
        vpnReady: true,
        ratePolicyEnforced: true,
      },
    },
    {
      authority: {
        ...client,
        observedAtMs: 999_999 - 5000,
        vpnReady: true,
        ratePolicyEnforced: true,
      },
    },
    {
      files: [
        { index: 0, name: 'payload', size: 8 },
        { index: 1, name: 'other', size: 8 },
      ],
    },
    { pieceStates: [2, 9] },
    { pieceHashes: ['0'.repeat(40), '0'.repeat(40)] },
    { info: [] },
  ];
  for (const change of changes) {
    const h = fixture();
    h.change(change);
    expect((await h.control.observe(h.binding)).state).toBe('unavailable');
    expect(h.post).not.toHaveBeenCalled();
  }
});

it('installs and proves a positive limit before starting a paused job', async () => {
  const h = fixture();
  const result = await h.control.apply(h.binding, {
    running: true,
    downloadLimitBytesPerSecond: 2500,
  });
  expect(h.post.mock.calls.map(([command]) => [command.path, command.fields.limit])).toEqual([
    ['/api/v2/torrents/setDownloadLimit', '2500'],
    ['/api/v2/torrents/start', undefined],
  ]);
  expect(result).toMatchObject({
    state: 'confirmed',
    observation: { phase: 'running', downloadLimitBytesPerSecond: 2500 },
  });
});

it('confirms pause before reducing an unlimited running job and never sends all/multiple hashes', async () => {
  const h = fixture();
  h.info['state'] = 'downloading';
  const result = await h.control.apply(h.binding, {
    running: true,
    downloadLimitBytesPerSecond: 2048,
  });
  expect(h.post.mock.calls.map(([command]) => command.path)).toEqual([
    '/api/v2/torrents/stop',
    '/api/v2/torrents/setDownloadLimit',
    '/api/v2/torrents/start',
  ]);
  expect(result.state).toBe('confirmed');
  for (const [command] of h.post.mock.calls)
    expect(command.fields.hashes).toMatch(/^[a-f0-9]{40}$/);
});

it('keeps already confirmed running limits without unnecessary writes and pauses without deleting', async () => {
  const h = fixture();
  h.info['state'] = 'downloading';
  h.info['dl_limit'] = 2048;
  h.props['dl_limit'] = 2048;
  expect(
    (await h.control.apply(h.binding, { running: true, downloadLimitBytesPerSecond: 2048 })).state,
  ).toBe('confirmed');
  expect(h.post).not.toHaveBeenCalled();
  expect(
    (await h.control.apply(h.binding, { running: false, downloadLimitBytesPerSecond: 0 })).state,
  ).toBe('confirmed');
  expect(h.post.mock.calls.map(([command]) => command.path)).toEqual(['/api/v2/torrents/stop']);
});

it('refuses run on VPN/policy loss or unsupported ordering, but can stop an owned job', async () => {
  for (const kind of ['vpn', 'policy', 'sequential'] as const) {
    const h = fixture();
    h.info['state'] = 'downloading';
    h.change({
      authority: {
        ...client,
        observedAtMs: 1_000_000,
        vpnReady: kind !== 'vpn',
        ratePolicyEnforced: kind !== 'policy',
      },
    });
    if (kind === 'sequential') h.info['seq_dl'] = false;
    const result = await h.control.apply(h.binding, {
      running: true,
      downloadLimitBytesPerSecond: 2048,
    });
    expect(result.state).toBe(kind === 'vpn' ? 'vpn_unavailable' : 'unsupported');
    expect(h.post.mock.calls.map(([command]) => command.path)).toEqual(['/api/v2/torrents/stop']);
    expect((await h.control.observe(h.binding)).state).toBe('confirmed');
  }
});

it('does not trust a successful POST receipt or an older lower cap as rate acknowledgement', async () => {
  const h = fixture();
  h.info['dl_limit'] = 1024;
  h.props['dl_limit'] = 1024;
  h.post.mockImplementation(async () => {});
  expect(
    (await h.control.apply(h.binding, { running: true, downloadLimitBytesPerSecond: 2048 })).state,
  ).toBe('unconfirmed');
  expect(h.post).toHaveBeenCalledTimes(1);
  expect(h.post.mock.calls[0]?.[0].path).toBe('/api/v2/torrents/setDownloadLimit');
  expect(
    (await h.control.apply(h.binding, { running: true, downloadLimitBytesPerSecond: 2048 })).state,
  ).toBe('recovery_required');
  expect(await h.control.drain()).toBe(false);
});

it('withdraws run admission when the confirmed pause reports VPN loss', async () => {
  const h = fixture();
  h.info['state'] = 'downloading';
  h.post.mockImplementation(async (command) => {
    expect(command.path).toBe('/api/v2/torrents/stop');
    h.info['state'] = 'stoppedDL';
    h.change({ authority: { ...h.snapshot().authority, vpnReady: false } });
  });
  expect(
    (await h.control.apply(h.binding, { running: true, downloadLimitBytesPerSecond: 2048 })).state,
  ).toBe('vpn_unavailable');
  expect(h.post).toHaveBeenCalledTimes(1);
  expect((await h.control.observe(h.binding)).state).toBe('confirmed');
});

it('fences a replaced client between the rate command and start', async () => {
  const h = fixture();
  h.post.mockImplementation(async (command) => {
    expect(command.path).toBe('/api/v2/torrents/setDownloadLimit');
    h.info['dl_limit'] = 2048;
    h.props['dl_limit'] = 2048;
    h.change({ authority: { ...h.snapshot().authority, namespaceId: 'replacement-namespace' } });
  });
  expect(
    (await h.control.apply(h.binding, { running: true, downloadLimitBytesPerSecond: 2048 })).state,
  ).toBe('unconfirmed');
  expect(h.post).toHaveBeenCalledTimes(1);
  expect((await h.control.observe(h.binding)).state).toBe('recovery_required');
});

it('requires externally fenced recovery after an uncertain POST even when lookup appears empty', async () => {
  const h = fixture();
  h.post.mockRejectedValue(new Error('PRIVATE transport details'));
  expect(
    (await h.control.apply(h.binding, { running: true, downloadLimitBytesPerSecond: 2048 })).state,
  ).toBe('unconfirmed');
  h.change({ info: [] });
  const reads = h.read.mock.calls.length;
  expect((await h.control.observe(h.binding)).state).toBe('recovery_required');
  expect(h.read).toHaveBeenCalledTimes(reads);
  expect(JSON.stringify(h.logger.warn.mock.calls)).not.toContain('PRIVATE');
});

it('fences rejected writes before a competing microtask can acquire the released slot', async () => {
  const h = fixture();
  let rejectPost: (error: Error) => void = () => undefined;
  let started: () => void = () => undefined;
  const postStarted = new Promise<void>((resolve) => {
    started = resolve;
  });
  const held = new Promise<void>((_resolve, reject) => {
    rejectPost = reject;
  });
  h.post.mockImplementation(() => {
    started();
    return held;
  });
  let settled = false;
  const first = h.control
    .apply(h.binding, { running: true, downloadLimitBytesPerSecond: 2048 })
    .finally(() => {
      settled = true;
    });
  await postStarted;
  const pending: ReturnType<QbittorrentControl['observe']>[] = [];
  const probing = new Promise<void>((resolve) => {
    let turns = 0;
    const probe = () => {
      pending.push(h.control.observe(h.binding));
      if (!settled && ++turns < 32) queueMicrotask(probe);
      else resolve();
    };
    queueMicrotask(probe);
  });
  rejectPost(new Error('Uncertain private write'));
  expect((await first).state).toBe('unconfirmed');
  await probing;
  for (const result of await Promise.all(pending))
    expect(['busy', 'recovery_required']).toContain(result.state);
  expect(h.read).toHaveBeenCalledTimes(1);
  expect(h.post).toHaveBeenCalledTimes(1);
});

it.each(['vpn', 'rate'] as const)(
  'compensates a proven unsafe start with pause (%s)',
  async (failure) => {
    const h = fixture();
    h.post.mockImplementation(async (command) => {
      if (command.path.endsWith('/setDownloadLimit')) {
        h.info['dl_limit'] = 2048;
        h.props['dl_limit'] = 2048;
      } else if (command.path.endsWith('/start')) {
        h.info['state'] = 'downloading';
        if (failure === 'vpn')
          h.change({ authority: { ...h.snapshot().authority, vpnReady: false } });
        else {
          h.info['dl_limit'] = -1;
          h.props['dl_limit'] = -1;
        }
      } else h.info['state'] = 'stoppedDL';
    });
    expect(
      (await h.control.apply(h.binding, { running: true, downloadLimitBytesPerSecond: 2048 }))
        .state,
    ).toBe('unconfirmed');
    expect(h.post.mock.calls.map(([command]) => command.path)).toEqual([
      '/api/v2/torrents/setDownloadLimit',
      '/api/v2/torrents/start',
      '/api/v2/torrents/stop',
    ]);
    expect(h.info['state']).toBe('stoppedDL');
    expect((await h.control.observe(h.binding)).state).toBe('recovery_required');
  },
);

it('retains the single occupied slot through cancellation of an uncooperative read', async () => {
  const h = fixture();
  let resolve: (value: QbittorrentSnapshot) => void = () => undefined;
  h.read.mockImplementationOnce(
    async () =>
      new Promise<QbittorrentSnapshot>((done) => {
        resolve = done;
      }),
  );
  const abort = new AbortController();
  const first = h.control.observe(h.binding, abort.signal);
  abort.abort();
  expect((await first).state).toBe('unconfirmed');
  expect((await h.control.observe(h.binding)).state).toBe('busy');
  resolve(h.snapshot());
  expect(await h.control.drain()).toBe(true);
  expect(h.post).not.toHaveBeenCalled();
});

it('rejects malformed or unlimited grants before IO and clamps oversized native rates downward', async () => {
  const h = fixture();
  for (const limit of [0, -1, 0.1, NaN, Infinity])
    expect(() =>
      h.control.apply(h.binding, { running: true, downloadLimitBytesPerSecond: limit }),
    ).toThrow(RangeError);
  expect(h.read).not.toHaveBeenCalled();
  expect(
    (
      await h.control.apply(h.binding, {
        running: true,
        downloadLimitBytesPerSecond: Number.MAX_SAFE_INTEGER,
      })
    ).state,
  ).toBe('confirmed');
  expect(h.post.mock.calls[0]?.[0].fields.limit).toBe('2147483647');
});

it('binds projected archive padding to the selected file fingerprint', () => {
  const h = fixture();
  const projected = { ...layout, fileSize: 7, tailPaddingBytes: 1 };
  const binding = {
    ...h.binding,
    expectedBytes: 7,
    layoutFingerprint: fingerprintPreparationLayout(projected),
  };
  h.info['total_size'] = 7;
  h.props['total_size'] = 7;
  h.props['tailPaddingBytes'] = 1;
  h.change({ files: [{ index: 0, name: 'payload', size: 7 }] });
  expect(observeQbittorrentTransfer(binding, client, h.snapshot(), 1_000_000)?.layout).toEqual(
    projected,
  );
  delete h.props['tailPaddingBytes'];
  expect(observeQbittorrentTransfer(binding, client, h.snapshot(), 1_000_000)).toBeUndefined();
});
