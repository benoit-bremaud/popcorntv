import { describe, expect, it } from 'vitest';
import type { StreamInfo } from './index.js';
import { rankVersions, versionVerdict } from './retrieval.js';
import type { RankedVersion, VersionEvidence } from './retrieval.js';

function stream(
  type: StreamInfo['type'],
  language: string | null = null,
  height = 720,
): StreamInfo {
  return {
    type,
    language,
    height: type === 'video' ? height : null,
    width: null,
    codec: 'fixture',
  };
}

function evidence(patch: Partial<VersionEvidence> = {}): VersionEvidence {
  return {
    originalLanguage: 'en',
    streams: [
      stream('video'),
      stream('audio', 'eng'),
      stream('audio', 'fre'),
      stream('subtitle', 'fra'),
    ],
    ...patch,
  };
}

describe('versionVerdict', () => {
  it.each(['unknown', 'mis', 'und', 'mul', 'zxx', 'zzz', 'qaa'])(
    'does not treat matching unknown metadata %s as original-language evidence',
    (code) => {
      const input = evidence({
        originalLanguage: code,
        streams: [
          stream('video'),
          stream('audio', code),
          stream('audio', 'fr'),
          stream('subtitle', 'fr'),
        ],
      });

      expect(versionVerdict(input)).toEqual({
        state: 'degraded',
        reasons: ['missing_original_audio'],
      });
    },
  );
  it('accepts the default quality, both audios and embedded French subtitles', () => {
    expect(versionVerdict(evidence())).toEqual({ state: 'conforming', reasons: [] });
  });

  it('accepts French as both original and French audio, including regional aliases', () => {
    expect(
      versionVerdict(
        evidence({
          originalLanguage: ' FR-ca ',
          streams: [stream('video'), stream('audio', 'fra'), stream('subtitle', 'fr-FR')],
        }),
      ),
    ).toEqual({ state: 'conforming', reasons: [] });
  });

  it('canonicalizes original ISO 639-2 bibliographic tags', () => {
    expect(
      versionVerdict(
        evidence({
          originalLanguage: 'de',
          streams: [
            stream('video'),
            stream('audio', 'ger'),
            stream('audio', 'fr'),
            stream('subtitle', 'fr'),
          ],
        }),
      ).state,
    ).toBe('conforming');
  });

  it('reports every missing item once and in a stable display order', () => {
    expect(versionVerdict(evidence({ streams: [stream('video', null, 360)] }))).toEqual({
      state: 'degraded',
      reasons: [
        'resolution_below_quality',
        'missing_original_audio',
        'missing_french_audio',
        'missing_french_subtitles',
      ],
    });
  });

  it.each([
    ['video', 'resolution_below_quality'],
    ['original', 'missing_original_audio'],
    ['french', 'missing_french_audio'],
    ['subtitle', 'missing_french_subtitles'],
  ] as const)('identifies only the missing %s property', (missing, reason) => {
    const streams = [
      ...(missing === 'video' ? [] : [stream('video')]),
      ...(missing === 'original' ? [] : [stream('audio', 'en')]),
      ...(missing === 'french' ? [] : [stream('audio', 'fr')]),
      ...(missing === 'subtitle' ? [] : [stream('subtitle', 'fr')]),
    ];

    expect(versionVerdict(evidence({ streams }))).toEqual({ state: 'degraded', reasons: [reason] });
  });

  it.each([null, '', 'und', 'mul', 'zxx', 'not a language'])(
    'does not infer original audio from unknown metadata %s',
    (originalLanguage) => {
      expect(versionVerdict(evidence({ originalLanguage })).reasons).toEqual([
        'missing_original_audio',
      ]);
    },
  );

  it('uses only associated external subtitles and never treats an unknown language as French', () => {
    const input = evidence({ streams: evidence().streams.filter((s) => s.type !== 'subtitle') });

    expect(versionVerdict({ ...input, externalSubtitleLanguages: [null, 'en'] }).reasons).toEqual([
      'missing_french_subtitles',
    ]);
    expect(versionVerdict({ ...input, externalSubtitleLanguages: ['fre'] }).state).toBe(
      'conforming',
    );
  });

  it.each(['en', null, 'und'])(
    'does not count an embedded subtitle tagged %s as French',
    (code) => {
      const input = evidence({
        streams: [
          ...evidence().streams.filter((s) => s.type !== 'subtitle'),
          stream('subtitle', code),
        ],
      });

      expect(versionVerdict(input).reasons).toEqual(['missing_french_subtitles']);
    },
  );

  it.each([719, null, NaN, Infinity])('degrades an insufficient or unknown height %s', (height) => {
    const streams = evidence().streams.map((s) => (s.type === 'video' ? { ...s, height } : s));

    expect(versionVerdict(evidence({ streams })).reasons).toEqual(['resolution_below_quality']);
  });

  it('applies a higher profile quality at the exact boundary', () => {
    expect(versionVerdict(evidence(), 1080).reasons).toEqual(['resolution_below_quality']);
    expect(
      versionVerdict(
        evidence({
          streams: evidence().streams.map((s) => (s.type === 'video' ? { ...s, height: 1080 } : s)),
        }),
        1080,
      ).state,
    ).toBe('conforming');
  });

  it.each([0, 719, 720.5, NaN, Infinity])('rejects invalid target quality %s', (quality) => {
    expect(() => versionVerdict(evidence(), quality)).toThrow(RangeError);
  });
});

function version(
  id: string,
  speed: number | null,
  peers: number | null,
  conforming = true,
): RankedVersion & { id: string } {
  return {
    id,
    measuredBytesPerSec: speed,
    peers,
    verdict: conforming
      ? { state: 'conforming', reasons: [] }
      : { state: 'degraded', reasons: ['missing_french_audio'] },
  };
}

describe('rankVersions', () => {
  it('picks speed before peers and never picks a faster degraded version', () => {
    const versions = [
      version('many-peers', 10, 100),
      version('fast', 20, 1),
      version('degraded', 100, 100, false),
      version('tie-more-peers', 20, 2),
    ];
    const before = versions.map((v) => ({
      ...v,
      verdict: { ...v.verdict, reasons: [...v.verdict.reasons] },
    }));

    const result = rankVersions(versions);

    expect(result.selected?.id).toBe('tie-more-peers');
    expect(result.conforming.map((v) => v.id)).toEqual(['tie-more-peers', 'fast', 'many-peers']);
    expect(result.degraded.map((v) => v.id)).toEqual(['degraded']);
    expect(versions).toEqual(before);
  });

  it('lists degraded-only versions fastest first without selecting one', () => {
    const result = rankVersions([version('slow', 1, 20, false), version('fast', 2, 1, false)]);

    expect(result.selected).toBeNull();
    expect(result.conforming).toEqual([]);
    expect(result.degraded.map((v) => v.id)).toEqual(['fast', 'slow']);
  });

  it('treats unknown and invalid observations as unmeasured and keeps complete ties stable', () => {
    const result = rankVersions([
      version('unknown', null, null),
      version('nan', NaN, -1),
      version('zero', 0, 0),
      version('infinite', Infinity, NaN),
      version('negative', -1, Infinity),
      version('peer', null, 1),
    ]);

    expect(result.conforming.map((v) => v.id)).toEqual([
      'zero',
      'peer',
      'unknown',
      'nan',
      'infinite',
      'negative',
    ]);
    expect(result.selected?.id).toBe('zero');
  });

  it('returns no selection or alternatives for empty input', () => {
    expect(rankVersions([])).toEqual({ selected: null, conforming: [], degraded: [] });
  });
});
