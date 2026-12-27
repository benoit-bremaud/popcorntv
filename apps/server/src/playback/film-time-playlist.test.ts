import { describe, expect, it } from 'vitest';
import { withFilmTime } from './film-time-playlist.js';

function written(target: number, ...durations: readonly number[]): string {
  const segments = durations.map(
    (duration, index) => `#EXTINF:${duration.toFixed(6)},\nsegment-0000${index}.ts\n`,
  );
  return `#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:${target}\n#EXT-X-MEDIA-SEQUENCE:0\n#EXT-X-PLAYLIST-TYPE:EVENT\n${segments.join('')}`;
}

/** Durations of the gap segments, in order. */
function gaps(playlist: string): number[] {
  return [...playlist.matchAll(/#EXT-X-GAP\n#EXTINF:([\d.]+),\ngap\.ts\n/g)].map((match) =>
    Number(match[1]),
  );
}

describe('withFilmTime', () => {
  it('declares the part before the offset as gap segments, then the written ones', () => {
    const playlist = withFilmTime(written(6, 6), 15);

    expect(playlist).toBe(
      '#EXTM3U\n#EXT-X-VERSION:8\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:0\n#EXT-X-PLAYLIST-TYPE:EVENT\n' +
        '#EXT-X-GAP\n#EXTINF:6.000000,\ngap.ts\n' +
        '#EXT-X-GAP\n#EXTINF:6.000000,\ngap.ts\n' +
        '#EXT-X-GAP\n#EXTINF:3.000000,\ngap.ts\n' +
        '#EXT-X-DISCONTINUITY\n#EXTINF:6.000000,\nsegment-00000.ts\n',
    );
  });

  it.each([
    ['a whole number of segments', 12, [6, 6]],
    ['less than one segment', 0.5, [0.5]],
    ['the fractional keyframe of a copied film', 28.333333, [6, 6, 6, 6, 4.333333]],
  ])('covers %s', (_case, offsetSec, expected) => {
    expect(gaps(withFilmTime(written(6, 6), offsetSec))).toEqual(expected);
  });

  it('keeps the same gap when FFmpeg raises the target duration (copied film)', () => {
    const before = withFilmTime(written(6, 6), 30);
    const after = withFilmTime(written(11, 6, 11), 30);

    expect(gaps(after)).toEqual(gaps(before));
    expect(after).toContain('#EXT-X-TARGETDURATION:11\n');
  });

  it('raises a target duration shorter than the gap segments', () => {
    expect(withFilmTime(written(2, 2), 30)).toContain('#EXT-X-TARGETDURATION:6\n');
  });

  it('keeps the end of a finished playlist', () => {
    const finished = `${written(6, 6)}#EXT-X-ENDLIST\n`;

    expect(withFilmTime(finished, 6).endsWith('segment-00000.ts\n#EXT-X-ENDLIST\n')).toBe(true);
  });

  it('changes nothing from the start of the film', () => {
    expect(withFilmTime(written(6, 6), 0)).toBe(written(6, 6));
  });

  it('changes nothing before the first segment', () => {
    expect(withFilmTime(written(6), 30)).toBe(written(6));
  });

  it('declares a two-hour part', () => {
    const durations = gaps(withFilmTime(written(6, 6), 7199));

    expect(durations).toHaveLength(1200);
    expect(durations.reduce((sum, value) => sum + value, 0)).toBeCloseTo(7199, 3);
  });
});
