import { createHash } from 'node:crypto';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RetrievalQueueStatus } from '@popcorntv/shared';
import { fingerprintPreparationLayout } from '../retrieval/verified-ranges.js';
import type { OpenResult, VerifiedSessionSource } from './session-manager.js';
import type { RetrievedMovieBinding } from './retrieved-movie-repository.js';
import { RetrievedMoviePlayback } from './retrieved-movie-playback.js';
import type { RetrievedMovieObservation } from './retrieved-movie-playback.js';

afterEach(() => {
  vi.restoreAllMocks();
});

const layout = {
  fileSize: 16,
  pieceSize: 4,
  pieceHashes: ['abcd', 'efgh', 'ijkl', 'mnop'].map((part) =>
    createHash('sha1').update(part).digest('hex'),
  ),
};
const binding: RetrievedMovieBinding = {
  tmdbId: 603,
  targetId: 'target-1',
  generationId: 'generation-1',
  attemptId: 'attempt-1',
  backend: 'fixture',
  upstreamReference: 'private-transfer',
  sourceId: 'private-source',
  layoutFingerprint: fingerprintPreparationLayout(layout),
  fileSize: layout.fileSize,
};
const captions = 'WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nBonjour\n';
const NOW = 1_000_000;
const principal = { accountId: 'account-1', profileId: 'profile-1' };
const opener = { userId: 'account-1', role: 'owner' as const };

function observation(change: Partial<RetrievedMovieObservation> = {}): RetrievedMovieObservation {
  return {
    ...binding,
    layout,
    durationSec: 60,
    measuredBitsPerSec: 1000,
    observedAtMs: NOW,
    vpnReady: true,
    container: 'mp4',
    frontIndexed: true,
    encrypted: false,
    verifiedStartBytes: layout.fileSize,
    media: {
      originalLanguage: 'fr',
      streams: [
        { type: 'video', codec: 'h264', height: 720, width: 1280, language: null },
        { type: 'audio', codec: 'aac', height: null, width: null, language: 'fra' },
        { type: 'audio', codec: 'aac', height: null, width: null, language: 'fra' },
      ],
    },
    frenchCaptions: { complete: true, text: captions },
    ...change,
  };
}

function demand(state: RetrievalQueueStatus['state'], retryAtMs: number | null = null) {
  return { state, reason: null, retryAtMs } satisfies RetrievalQueueStatus;
}

function harness(
  options: {
    observed?: RetrievedMovieObservation | undefined;
    adult?: boolean;
    refresh?: { state: string; ranges?: { start: number; end: number }[] };
  } = {},
) {
  let current: RetrievedMovieBinding | undefined = binding;
  let adult = options.adult ?? true;
  let canRequest = true;
  let observed: RetrievedMovieObservation | undefined =
    'observed' in options ? options.observed : observation();
  const logger = { warn: vi.fn() };
  const inspect = vi.fn<
    (
      binding: RetrievedMovieBinding,
      signal: AbortSignal,
    ) => Promise<RetrievedMovieObservation | undefined>
  >(async () => observed);
  const refresh = vi.fn<
    (
      id: string,
      signal?: AbortSignal,
    ) => Promise<{ state: string; ranges?: { start: number; end: number }[] }>
  >(async () =>
    options.refresh
      ? options.refresh
      : { state: 'reconciled', ranges: [{ start: 0, end: layout.fileSize }] },
  );
  const cache = {
    refresh,
    isCurrent: vi.fn(() => true),
    pin: vi.fn(() => 'pin-token'),
    unpin: vi.fn(() => true),
  };
  const sessions = {
    open: vi.fn<(...args: unknown[]) => Promise<OpenResult>>(async () => ({
      kind: 'ready',
      id: 'session-1',
      offsetSec: 0,
    })),
    close: vi.fn<(id: string) => Promise<boolean>>(async () => true),
  };
  const scheduler = {
    canRequest: vi.fn(() => canRequest),
    request: vi.fn<(...args: unknown[]) => Promise<RetrievalQueueStatus>>(async () =>
      demand('retrieving'),
    ),
    close: vi.fn<(...args: unknown[]) => Promise<void>>(async () => undefined),
  };
  const authorize = vi.fn(() => ({ adult, group: 'household' as const }));
  const find = vi.fn<(tmdbId: number) => RetrievedMovieBinding | undefined>(() => current);
  const service = new RetrievedMoviePlayback(
    {
      // The cache double is the boundary; only the methods the service uses are provided.
      cache: cache as never,
      repository: { list: () => [] },
      files: { read: async () => undefined } as never,
      inspect,
    },
    { find },
    sessions as never,
    scheduler as never,
    authorize,
    logger,
    () => NOW,
  );
  return {
    service,
    logger,
    inspect,
    refresh,
    cache,
    sessions,
    scheduler,
    authorize,
    find,
    setCurrent: (value: RetrievedMovieBinding | undefined) => {
      current = value;
    },
    setAdult: (value: boolean) => {
      adult = value;
    },
    setCanRequest: (value: boolean) => {
      canRequest = value;
    },
    setObserved: (value: RetrievedMovieObservation | undefined) => {
      observed = value;
    },
    open: (audioIndex = 0, signal?: AbortSignal) =>
      service.open(opener, principal.profileId, 603, audioIndex, signal),
    readiness: (signal?: AbortSignal) => service.readiness(principal, 603, signal),
  };
}

describe('RetrievedMoviePlayback authorization', () => {
  it('allows an adult account whose scheduler admits the principal', () => {
    expect(harness().service.allowed(principal)).toBe(true);
  });

  it.each([
    ['a non-adult account', (h: ReturnType<typeof harness>) => h.setAdult(false)],
    ['a scheduler refusal', (h: ReturnType<typeof harness>) => h.setCanRequest(false)],
  ])('refuses %s without inspecting media', async (_name, deny) => {
    const h = harness();
    deny(h);
    expect(await h.open()).toEqual({ state: 'not_allowed', fillRatio: 0, retryAtMs: null });
    expect(await h.readiness()).toMatchObject({ state: 'not_allowed' });
    expect(h.inspect).not.toHaveBeenCalled();
  });

  it('refuses an unknown profile (no policy) and logs a throwing policy as unavailable', () => {
    const h = harness();
    h.authorize.mockReturnValueOnce(undefined as never);
    expect(h.service.allowed(principal)).toBe(false);
    h.authorize.mockImplementationOnce(() => {
      throw new Error('policy store down');
    });
    expect(h.service.allowed(principal)).toBe(false);
    expect(h.logger.warn).toHaveBeenCalledWith(
      { event: 'playback.retrieved.policy_unavailable' },
      expect.any(String),
    );
  });
});

describe('RetrievedMoviePlayback admission', () => {
  it('reports waiting without media inspection when no accepted movie is bound', async () => {
    const h = harness();
    h.setCurrent(undefined);
    expect(await h.open()).toEqual({ state: 'waiting', fillRatio: 0, retryAtMs: NOW + 1000 });
    expect(h.inspect).not.toHaveBeenCalled();
    expect(h.scheduler.request).not.toHaveBeenCalled();
  });

  it('refuses when the inspector has no evidence', async () => {
    const h = harness({ observed: undefined });
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(h.scheduler.request).not.toHaveBeenCalled();
  });

  it.each([
    ['tmdbId', 604],
    ['targetId', 'other'],
    ['generationId', 'other'],
    ['attemptId', 'other'],
    ['backend', 'other'],
    ['upstreamReference', 'other'],
    ['sourceId', 'other'],
    ['layoutFingerprint', 'other'],
    ['fileSize', 17],
  ] as const)('refuses evidence for another %s', async (field, value) => {
    const h = harness({ observed: observation({ [field]: value }) });
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(await h.readiness()).toMatchObject({ state: 'unavailable' });
  });

  it.each([
    ['older than 5 s', NOW - 5001],
    ['from the future', NOW + 1],
    ['negative', -1],
    ['fractional', NOW - 0.5],
    ['not a number', Number.NaN],
  ])('refuses evidence observed %s', async (_name, observedAtMs) => {
    const h = harness({ observed: observation({ observedAtMs }) });
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
  });

  it('accepts evidence exactly 5 s old', async () => {
    const h = harness({ observed: observation({ observedAtMs: NOW - 5000 }) });
    expect(await h.open()).toMatchObject({ state: 'ready' });
  });

  it('refuses a clock that is not a safe integer', async () => {
    const h = harness();
    const service = new RetrievedMoviePlayback(
      {
        cache: h.cache as never,
        repository: { list: () => [] },
        files: { read: vi.fn() } as never,
        inspect: h.inspect,
      },
      { find: h.find },
      h.sessions as never,
      h.scheduler as never,
      h.authorize,
      h.logger,
      () => -1,
    );
    expect(await service.open(opener, principal.profileId, 603, 0)).toMatchObject({
      state: 'unavailable',
    });
  });

  it('asks the owner to retry when the VPN is not ready', async () => {
    const h = harness({ observed: observation({ vpnReady: false }) });
    expect(await h.open()).toEqual({
      state: 'vpn_unavailable',
      fillRatio: 0,
      retryAtMs: NOW + 1000,
    });
    expect(h.scheduler.request).not.toHaveBeenCalled();
  });

  it.each([
    ['piece hashes that are not a list', { layout: { ...layout, pieceHashes: 'abc' as never } }],
    [
      'too many pieces',
      { layout: { ...layout, pieceHashes: new Array<string>(65_537).fill('00') } },
    ],
    ['streams that are not a list', { media: { originalLanguage: 'fr', streams: null as never } }],
    [
      'too many streams',
      {
        media: {
          originalLanguage: 'fr',
          streams: new Array(129).fill({
            type: 'audio',
            codec: 'aac',
            height: null,
            width: null,
            language: 'fra',
          }),
        },
      },
    ],
  ])('refuses %s as unsupported', async (_name, change) => {
    const h = harness({ observed: observation(change) });
    expect(await h.open()).toMatchObject({ state: 'unsupported' });
  });

  it('refuses a layout whose fingerprint or size differs from the durable binding', async () => {
    const other = { ...layout, pieceHashes: [...layout.pieceHashes].reverse() };
    expect(await harness({ observed: observation({ layout: other }) }).open()).toMatchObject({
      state: 'unavailable',
    });
    const bigger = { ...layout, fileSize: 17 };
    expect(await harness({ observed: observation({ layout: bigger }) }).open()).toMatchObject({
      state: 'unavailable',
    });
  });

  it.each([
    ['another container', { container: 'other' as const }],
    ['a back-indexed file', { frontIndexed: false }],
    ['an encrypted file', { encrypted: true }],
    ['no captions', { frenchCaptions: null }],
    ['incomplete captions', { frenchCaptions: { complete: false, text: captions } }],
    ['malformed captions', { frenchCaptions: { complete: true, text: 'not vtt' } }],
    ['a non-positive duration', { durationSec: 0 }],
  ])('refuses %s as unsupported', async (_name, change) => {
    const h = harness({ observed: observation(change) });
    expect(await h.open()).toMatchObject({ state: 'unsupported' });
    expect(h.sessions.open).not.toHaveBeenCalled();
  });

  it.each([
    ['an audio index past the last track', 2, undefined],
    ['a fractional audio index', 0.5, undefined],
    ['a negative audio index', -1, undefined],
    [
      'a non-AAC track',
      0,
      [
        { type: 'video', codec: 'h264', height: 720, width: 1280, language: null },
        { type: 'audio', codec: 'ac3', height: null, width: null, language: 'fra' },
      ],
    ],
    [
      'a non-H.264 video',
      0,
      [
        { type: 'video', codec: 'hevc', height: 720, width: 1280, language: null },
        { type: 'audio', codec: 'aac', height: null, width: null, language: 'fra' },
      ],
    ],
    ['no video', 0, [{ type: 'audio', codec: 'aac', height: null, width: null, language: 'fra' }]],
    [
      'a version below the quality bar',
      0,
      [
        { type: 'video', codec: 'h264', height: 480, width: 640, language: null },
        { type: 'audio', codec: 'aac', height: null, width: null, language: 'fra' },
      ],
    ],
  ] as const)('refuses %s as unsupported', async (_name, audioIndex, streams) => {
    const base = observation();
    const h = harness({
      observed: streams ? { ...base, media: { ...base.media, streams: [...streams] } } : base,
    });
    expect(await h.open(audioIndex)).toMatchObject({ state: 'unsupported' });
    expect(h.sessions.open).not.toHaveBeenCalled();
  });

  it('matches codecs case-insensitively and selects the requested audio track', async () => {
    const base = observation();
    const h = harness({
      observed: {
        ...base,
        media: {
          ...base.media,
          streams: [
            { type: 'video', codec: 'H264', height: 720, width: 1280, language: null },
            { type: 'audio', codec: 'AAC', height: null, width: null, language: 'fra' },
            { type: 'audio', codec: 'Aac', height: null, width: null, language: 'fra' },
          ],
        },
      },
    });
    expect(await h.open(1)).toMatchObject({ state: 'ready' });
    expect(h.sessions.open.mock.calls[0]?.[4]).toBe(1);
  });

  it.each([
    ['negative', -1],
    ['past the file', layout.fileSize + 1],
    ['fractional', 1.5],
    ['not finite', Number.POSITIVE_INFINITY],
  ])('refuses a verified start window that is %s', async (_name, verifiedStartBytes) => {
    const h = harness({ observed: observation({ verifiedStartBytes }) });
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(h.refresh).not.toHaveBeenCalled();
  });

  it('waits with the fill ratio when the verified start window is short', async () => {
    const h = harness({ observed: observation({ verifiedStartBytes: 0 }) });
    expect(await h.open()).toEqual({ state: 'waiting', fillRatio: 0, retryAtMs: NOW + 1000 });
    const readiness = await harness({
      observed: observation({ verifiedStartBytes: 0 }),
    }).readiness();
    expect(readiness).toMatchObject({ state: 'waiting' });
  });

  describe('without inspector-verified bytes', () => {
    it('reads the contiguous prefix from the reconciled ledger', async () => {
      const h = harness({ observed: observation({ verifiedStartBytes: undefined }) });
      expect(await h.readiness()).toMatchObject({ state: 'buffered', fillRatio: 1 });
      expect(h.refresh).toHaveBeenCalledWith('generation-1', expect.any(AbortSignal));
    });

    it('treats a ledger with no range from byte 0 as nothing verified', async () => {
      const h = harness({
        observed: observation({ verifiedStartBytes: undefined }),
        refresh: { state: 'reconciled', ranges: [{ start: 4, end: 16 }] },
      });
      expect(await h.open()).toMatchObject({ state: 'waiting', fillRatio: 0 });
    });

    it('reports a partially filled prefix as waiting', async () => {
      const h = harness({
        observed: observation({ verifiedStartBytes: undefined }),
        refresh: { state: 'reconciled', ranges: [{ start: 0, end: 1 }] },
      });
      const result = await h.open();
      if (result.state === 'ready') throw new Error('Expected a pending state');
      expect(result.state).toBe('waiting');
      expect(result.fillRatio).toBeGreaterThan(0);
      expect(result.fillRatio).toBeLessThan(1);
    });

    it.each([
      ['busy', 'busy'],
      ['reconciliation_required', 'unavailable'],
      ['stale_epoch', 'unavailable'],
    ])('maps a %s cache refresh to %s', async (state, expected) => {
      const h = harness({
        observed: observation({ verifiedStartBytes: undefined }),
        refresh: { state },
      });
      expect(await h.open()).toMatchObject({ state: expected });
      expect(h.scheduler.request).not.toHaveBeenCalled();
    });
  });

  it('re-reads durable acceptance after probing and refuses a redirected or retired movie', async () => {
    for (const after of [undefined, { ...binding, generationId: 'generation-2' }]) {
      const h = harness();
      h.inspect.mockImplementation(async () => {
        // Durable state changes while the probe runs; the first find() already happened.
        h.find.mockReturnValueOnce(binding).mockReturnValue(after);
        return observation();
      });
      expect(await h.open()).toMatchObject({ state: 'unavailable' });
      expect(h.sessions.open).not.toHaveBeenCalled();
    }
  });

  it('refuses when authorization is revoked while the probe runs', async () => {
    const h = harness();
    h.inspect.mockImplementation(async () => {
      h.setAdult(false);
      return observation();
    });
    expect(await h.open()).toMatchObject({ state: 'not_allowed' });
    expect(await h.readiness()).toMatchObject({ state: 'not_allowed' });
  });

  it('refuses when authorization is revoked after the buffer check', async () => {
    const h = harness();
    // allowed() runs at entry, after probing and in the final re-check: revoke on the third.
    let calls = 0;
    h.authorize.mockImplementation(() => {
      calls += 1;
      return { adult: calls < 3, group: 'household' as const };
    });
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(h.scheduler.request).not.toHaveBeenCalled();
  });
});

describe('RetrievedMoviePlayback readiness', () => {
  it('answers buffered without opening a session or a scheduler consumer', async () => {
    const h = harness();
    expect(await h.readiness()).toEqual({
      state: 'buffered',
      fillRatio: 1,
      retryAtMs: null,
      playbackMayPause: true,
    });
    expect(h.sessions.open).not.toHaveBeenCalled();
    expect(h.scheduler.request).not.toHaveBeenCalled();
  });

  it('reports busy while another admission holds the single slot', async () => {
    const h = harness();
    let release: (value: RetrievedMovieObservation) => void = () => undefined;
    h.inspect.mockImplementationOnce(
      () =>
        new Promise<RetrievedMovieObservation>((resolve) => {
          release = resolve;
        }),
    );
    const first = h.readiness();
    expect(await h.readiness()).toEqual({ state: 'busy', fillRatio: 0, retryAtMs: NOW + 1000 });
    expect(await h.open()).toMatchObject({ state: 'busy' });
    release(observation());
    expect(await first).toMatchObject({ state: 'buffered' });
    expect(await h.readiness()).toMatchObject({ state: 'buffered' });
  });

  it('logs and reports unavailable when the inspector fails', async () => {
    const h = harness();
    h.inspect.mockRejectedValueOnce(new Error('ffprobe crashed'));
    expect(await h.readiness()).toMatchObject({ state: 'unavailable', retryAtMs: NOW + 1000 });
    expect(h.logger.warn).toHaveBeenCalledWith(
      { event: 'playback.retrieved.readiness_unavailable' },
      expect.any(String),
    );
  });

  it('reports unavailable when the caller disconnects before the probe settles', async () => {
    const h = harness();
    const caller = new AbortController();
    h.inspect.mockImplementationOnce(async () => {
      caller.abort();
      return observation();
    });
    expect(await h.readiness(caller.signal)).toMatchObject({ state: 'unavailable' });
  });

  it('refuses an already disconnected caller without waiting for the probe', async () => {
    const h = harness();
    const caller = new AbortController();
    caller.abort();
    expect(await h.readiness(caller.signal)).toMatchObject({ state: 'unavailable' });
  });
});

describe('RetrievedMoviePlayback open', () => {
  it('opens an HLS session for the verified generation and hands off an owned source', async () => {
    const h = harness();
    const result = await h.open();
    expect(result).toEqual({
      state: 'ready',
      playback: {
        mode: 'hls',
        sessionId: 'session-1',
        url: '/playback/sessions/session-1/index.m3u8',
        startSec: 0,
        offsetSec: 0,
      },
      durationSec: 60,
      playbackMayPause: true,
      subtitle: { language: 'fr', url: '/playback/sessions/session-1/captions-fr.vtt' },
    });
    expect(h.scheduler.request).toHaveBeenCalledWith(
      principal,
      expect.stringMatching(/^playback_/),
      'target-1',
      'playback',
    );
    const [, input, streams, startSec, audioIndex, source] = h.sessions.open.mock.calls[0] ?? [];
    expect(input).toBe('pipe:0');
    expect(streams).toHaveLength(3);
    expect([startSec, audioIndex]).toEqual([0, 0]);
    expect(h.scheduler.close).not.toHaveBeenCalled();
    expect((source as VerifiedSessionSource).captions).toContain('Bonjour');
  });

  it('keeps the playback lease until the session releases the owned source', async () => {
    const h = harness();
    await h.open();
    const source = h.sessions.open.mock.calls[0]?.[5] as VerifiedSessionSource;
    expect(source.authorized?.()).toBe(true);
    h.setAdult(false);
    expect(source.authorized?.()).toBe(false);
    h.cache.unpin.mockClear();
    await source.release();
    await source.release();
    expect(h.scheduler.close).toHaveBeenCalledTimes(1);
    expect(h.cache.unpin).toHaveBeenCalledTimes(1);
    await source.withdraw?.();
    expect(h.scheduler.close).toHaveBeenCalledTimes(1);
  });

  it('refuses a second open while the slot is held and frees it afterwards', async () => {
    const h = harness();
    const [first, second] = await Promise.all([h.open(), h.open()]);
    expect([first.state, second.state].sort()).toEqual(['busy', 'ready']);
    expect(await h.open()).toMatchObject({ state: 'ready' });
  });

  it.each([
    ['not_allowed', 'not_allowed'],
    ['vpn_unavailable', 'vpn_unavailable'],
    ['source_unavailable', 'source_unavailable'],
    ['queued', 'busy'],
    ['busy', 'busy'],
    ['stopped', 'busy'],
    ['unavailable', 'busy'],
    ['not_configured', 'busy'],
  ] as const)('maps scheduler demand %s to %s and releases everything', async (state, expected) => {
    const h = harness();
    h.scheduler.request.mockResolvedValueOnce(demand(state, NOW + 5000));
    const result = await h.open();
    expect(result).toEqual({ state: expected, fillRatio: 1, retryAtMs: NOW + 5000 });
    expect(h.sessions.open).not.toHaveBeenCalled();
    expect(h.scheduler.close).toHaveBeenCalledTimes(1);
  });

  it('accepts a buffered scheduler state', async () => {
    const h = harness();
    h.scheduler.request.mockResolvedValueOnce(demand('buffered'));
    expect(await h.open()).toMatchObject({ state: 'ready' });
  });

  it('withdraws demand when the movie changes between admission and scheduling', async () => {
    const h = harness();
    h.scheduler.request.mockImplementationOnce(async () => {
      h.setCurrent({ ...binding, attemptId: 'attempt-2' });
      h.find.mockReturnValue({ ...binding, attemptId: 'attempt-2' });
      return demand('retrieving');
    });
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(h.sessions.open).not.toHaveBeenCalled();
    expect(h.scheduler.close).toHaveBeenCalledTimes(1);
  });

  it('withdraws demand when the movie is retired after scheduling', async () => {
    const h = harness();
    h.scheduler.request.mockImplementationOnce(async () => {
      h.find.mockReturnValue(undefined);
      return demand('retrieving');
    });
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(h.scheduler.close).toHaveBeenCalledTimes(1);
  });

  it('withdraws demand when authorization is revoked after scheduling', async () => {
    const h = harness();
    h.scheduler.request.mockImplementationOnce(async () => {
      h.setAdult(false);
      return demand('retrieving');
    });
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(h.scheduler.close).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['busy', 'busy'],
    ['not_playable', 'unsupported'],
    ['failed', 'unavailable'],
  ] as const)('maps a %s session manager answer to %s', async (kind, expected) => {
    const h = harness();
    h.sessions.open.mockResolvedValueOnce({ kind });
    expect(await h.open()).toMatchObject({ state: expected });
    expect(h.sessions.close).not.toHaveBeenCalled();
  });

  it('closes the session it just opened when the caller disconnected meanwhile', async () => {
    const h = harness();
    const caller = new AbortController();
    h.sessions.open.mockImplementationOnce(async () => {
      caller.abort();
      return { kind: 'ready', id: 'session-9', offsetSec: 0 };
    });
    expect(await h.open(0, caller.signal)).toMatchObject({ state: 'unavailable' });
    expect(h.sessions.close).toHaveBeenCalledWith('session-9');
  });

  it('closes the session it just opened when authorization was revoked meanwhile', async () => {
    const h = harness();
    h.sessions.open.mockImplementationOnce(async () => {
      h.setAdult(false);
      return { kind: 'ready', id: 'session-9', offsetSec: 0 };
    });
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(h.sessions.close).toHaveBeenCalledWith('session-9');
  });

  it('withdraws the demand and unpins when the scheduler fails', async () => {
    const h = harness();
    h.scheduler.request.mockRejectedValueOnce(new Error('scheduler down'));
    expect(await h.open()).toMatchObject({ state: 'unavailable', retryAtMs: NOW + 1000 });
    expect(h.scheduler.close).toHaveBeenCalledTimes(1);
    expect(h.logger.warn).toHaveBeenCalledWith(
      { event: 'playback.retrieved.open_unavailable' },
      expect.any(String),
    );
  });

  it('releases the pinned source when the session manager throws before keeping it', async () => {
    const h = harness();
    h.sessions.open.mockRejectedValueOnce(new Error('spawn failed'));
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    // Ownership was handed to the session manager: the service must not double release.
    expect(h.scheduler.close).not.toHaveBeenCalled();
  });

  it('reports unavailable when the playback pin cannot be taken and withdraws demand', async () => {
    const h = harness();
    h.cache.pin.mockReturnValue(undefined as never);
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(h.scheduler.close).toHaveBeenCalledTimes(1);
    expect(h.sessions.open).not.toHaveBeenCalled();
  });

  it('reports unavailable when the caller disconnects while the inspector runs', async () => {
    const h = harness();
    const caller = new AbortController();
    h.inspect.mockImplementationOnce(async () => {
      caller.abort();
      return observation();
    });
    expect(await h.open(0, caller.signal)).toMatchObject({ state: 'unavailable' });
    expect(h.scheduler.request).not.toHaveBeenCalled();
  });
});

describe('RetrievedMoviePlayback stop', () => {
  it('confirms immediately when idle and refuses new work afterwards', async () => {
    const h = harness();
    expect(await h.service.stop()).toBe(true);
    expect(await h.open()).toMatchObject({ state: 'unavailable' });
    expect(await h.readiness()).toMatchObject({ state: 'unavailable' });
    expect(h.inspect).not.toHaveBeenCalled();
  });

  it('waits for an in-flight admission to settle', async () => {
    const h = harness();
    let release: (value: RetrievedMovieObservation) => void = () => undefined;
    h.inspect.mockImplementationOnce(
      () =>
        new Promise<RetrievedMovieObservation>((resolve) => {
          release = resolve;
        }),
    );
    const opening = h.open();
    const stopping = h.service.stop();
    release(observation());
    expect(await opening).toMatchObject({ state: 'unavailable' });
    expect(await stopping).toBe(true);
    expect(h.sessions.open).not.toHaveBeenCalled();
  });

  it('settles when the in-flight admission fails', async () => {
    const h = harness();
    let fail: (error: Error) => void = () => undefined;
    h.inspect.mockImplementationOnce(
      () =>
        new Promise<RetrievedMovieObservation>((_resolve, reject) => {
          fail = reject;
        }),
    );
    const opening = h.open();
    const stopping = h.service.stop();
    fail(new Error('probe killed'));
    await opening;
    expect(await stopping).toBe(true);
  });

  it('reports an unconfirmed shutdown when the admission never settles', async () => {
    const h = harness();
    h.inspect.mockImplementationOnce(() => new Promise<RetrievedMovieObservation>(() => undefined));
    const opening = h.open();
    expect(await h.service.stop()).toBe(false);
    expect(await opening).toMatchObject({ state: 'unavailable' });
    expect(h.logger.warn).toHaveBeenCalledWith(
      { event: 'playback.retrieved.shutdown_unconfirmed' },
      expect.any(String),
    );
  }, 10_000);
});
