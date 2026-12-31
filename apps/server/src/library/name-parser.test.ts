import { describe, expect, it } from 'vitest';
import { isExtra, parseMediaName } from './name-parser.js';

describe('parseMediaName — films (Plex / Jellyfin conventions)', () => {
  it.each([
    ['Film.mkv', 'Film'],
    ['Film-.mkv', 'Film'],
    ['Film-- -._.mkv', 'Film'],
    ['-- Film-Part --.mkv', '-- Film-Part'],
    ['Film__Part...One--.mkv', 'Film Part One'],
    ['Film—.mkv', 'Film—'],
    ['Film–.mkv', 'Film–'],
    ['Film--\u200b.mkv', 'Film--\u200b'],
    ['Film--\u0085.mkv', 'Film--\u0085'],
    ['Film--\ud800.mkv', 'Film--\ud800'],
    ['---___ .mkv', '---___ '],
  ])('preserves cleanup and raw-stem fallback for %j', (path, title) => {
    expect(parseMediaName(path, 'films')).toMatchObject({ kind: 'film', title, year: null });
  });

  it.each([
    '\u0009',
    '\u000a',
    '\u000b',
    '\u000c',
    '\u000d',
    '\u0020',
    '\u00a0',
    '\u1680',
    '\u2000',
    '\u2001',
    '\u2002',
    '\u2003',
    '\u2004',
    '\u2005',
    '\u2006',
    '\u2007',
    '\u2008',
    '\u2009',
    '\u200a',
    '\u2028',
    '\u2029',
    '\u202f',
    '\u205f',
    '\u3000',
    '\ufeff',
  ])('keeps ECMAScript whitespace normalization for %j', (space) => {
    expect(parseMediaName(`Film${space}Part--.mkv`, 'films').title).toBe('Film Part');
    expect(parseMediaName(`Film--${space}.mkv`, 'films').title).toBe('Film');
  });

  it('preserves metadata when cleanup is applied to titles, editions and series folders', () => {
    expect(parseMediaName('Film-- (2020) {edition-Cut --} [tmdbid-1].mkv', 'films')).toMatchObject({
      title: 'Film',
      year: 2020,
      edition: 'Cut --',
      providerIds: { tmdb: '1' },
    });
    expect(parseMediaName('Film (2020) - Cut --.mkv', 'films')).toMatchObject({
      title: 'Film',
      edition: 'Cut',
    });
    expect(parseMediaName('Show--/Season 01/S01E02.mkv', 'series')).toMatchObject({
      title: 'Show',
      season: 1,
      episode: 2,
    });
  });

  it('preserves long matching and nonmatching suffix results without a timing threshold', () => {
    const run = '-'.repeat(16_384);
    expect(parseMediaName(`Film${run} (2020).mkv`, 'films')).toMatchObject({
      title: 'Film',
      year: 2020,
    });
    expect(parseMediaName(`Film${run}X (2020).mkv`, 'films')).toMatchObject({
      title: `Film${run}X`,
      year: 2020,
    });
  });

  it('reads title and year from the file name', () => {
    expect(parseMediaName('Interstellar (2014).mkv', 'films')).toMatchObject({
      kind: 'film',
      title: 'Interstellar',
      year: 2014,
      providerIds: {},
      edition: null,
      part: null,
    });
  });

  it('keeps a year-like number inside the title', () => {
    expect(parseMediaName('Blade Runner 2049 (2017).mkv', 'films')).toMatchObject({
      title: 'Blade Runner 2049',
      year: 2017,
    });
    expect(parseMediaName('1917 (2019).mkv', 'films')).toMatchObject({ title: '1917', year: 2019 });
  });

  it('only accepts a plausible year in parentheses', () => {
    expect(parseMediaName('Film (1080).mkv', 'films')).toMatchObject({
      title: 'Film (1080)',
      year: null,
    });
  });

  it('falls back to the movie folder when the file has no year', () => {
    expect(parseMediaName('Amélie (2001)/Amélie.mp4', 'films')).toMatchObject({
      title: 'Amélie',
      year: 2001,
    });
  });

  it('reads provider id tags in both Jellyfin and Plex forms', () => {
    expect(parseMediaName('Matrix (1999) [tmdbid-603].mkv', 'films')).toMatchObject({
      title: 'Matrix',
      year: 1999,
      providerIds: { tmdb: '603' },
    });
    expect(
      parseMediaName('Matrix (1999) {imdb-tt0133093}/Matrix (1999).mkv', 'films'),
    ).toMatchObject({
      providerIds: { imdb: 'tt0133093' },
    });
  });

  it('reads editions from the Plex tag or the Jellyfin version suffix', () => {
    expect(parseMediaName('Blade Runner (1982) {edition-Final Cut}.mkv', 'films')).toMatchObject({
      title: 'Blade Runner',
      edition: 'Final Cut',
    });
    expect(parseMediaName("Blade Runner (1982) - Director's Cut.mkv", 'films')).toMatchObject({
      edition: "Director's Cut",
    });
  });

  it('does not take a resolution label or the folder suffix as an edition', () => {
    expect(parseMediaName('Heat (1995) - 1080p.mkv', 'films')).toMatchObject({ edition: null });
    expect(parseMediaName('Heat (1995) - 4K.mkv', 'films')).toMatchObject({ edition: null });
    expect(parseMediaName('Heat (1995) - Remastered/Heat.mkv', 'films')).toMatchObject({
      title: 'Heat',
      year: 1995,
      edition: null,
    });
  });

  it.each([
    ['Lawrence (1962)-cd1.mkv', 1],
    ['Lawrence (1962) part2.mkv', 2],
    ['Lawrence (1962).disc b.mkv', 2],
    ['Lawrence (1962).disc a.mkv', 1],
    ['Lawrence (1962).disc D.mkv', 4],
  ])('reads the multi-part suffix of %s', (name, part) => {
    expect(parseMediaName(name, 'films')).toMatchObject({ part });
  });

  it('needs a separator before a part keyword', () => {
    expect(parseMediaName('Concept2 (2020).mkv', 'films')).toMatchObject({
      title: 'Concept2',
      year: 2020,
      part: null,
    });
    expect(parseMediaName('Concept2.mkv', 'films')).toMatchObject({
      title: 'Concept2',
      part: null,
    });
  });

  it('keeps a letter outside the supported a–d part range in the title', () => {
    expect(parseMediaName('Film.disc.e.mkv', 'films')).toMatchObject({
      title: 'Film disc e',
      part: null,
    });
  });

  it.each(['', '/', '\\', '/\\/'])(
    'handles empty path segments without inventing a title: %s',
    (path) => {
      expect(parseMediaName(path, 'films')).toMatchObject({ kind: 'film', title: '', year: null });
      expect(parseMediaName(path, 'series')).toMatchObject({
        kind: 'unknown',
        title: '',
        season: null,
      });
      expect(isExtra(path)).toBe(false);
    },
  );

  it('keeps an unknown name as a film with the stem and no year (spec 5a)', () => {
    expect(parseMediaName('Home Video.mp4', 'films')).toMatchObject({
      kind: 'film',
      title: 'Home Video',
      year: null,
    });
  });
});

describe('parseMediaName — series', () => {
  it('reads series, season and episode from the standard pattern', () => {
    expect(
      parseMediaName('Breaking Bad (2008)/Season 01/Breaking Bad S01E02 Cat.mkv', 'series'),
    ).toMatchObject({
      kind: 'episode',
      title: 'Breaking Bad',
      year: 2008,
      season: 1,
      episode: 2,
      episodeEnd: null,
    });
  });

  it.each(['S01E02-E03', 'S01E02E03', 's01e02-03'])('reads the episode range %s', (code) => {
    expect(parseMediaName(`Show/Season 01/Show ${code}.mkv`, 'series')).toMatchObject({
      season: 1,
      episode: 2,
      episodeEnd: 3,
    });
  });

  it('drops a range that ends before it starts', () => {
    expect(parseMediaName('Show/Season 01/Show S01E05-02.mkv', 'series')).toMatchObject({
      episode: 5,
      episodeEnd: null,
    });
  });

  it('prefers the show folder over the text before the episode code', () => {
    expect(parseMediaName('Dark/Season 01/Dark.2017.S01E01.mkv', 'series')).toMatchObject({
      title: 'Dark',
    });
  });

  it('takes the series name from the show folder when the file has none', () => {
    expect(parseMediaName('Breaking Bad/Season 01/S01E02.mkv', 'series')).toMatchObject({
      title: 'Breaking Bad',
      season: 1,
      episode: 2,
    });
    expect(parseMediaName('Dark/Season 02/2x03.mkv', 'series')).toMatchObject({
      title: 'Dark',
      season: 2,
      episode: 3,
    });
  });

  it.each([
    ['The.Wire/Season.01/The.Wire.S01E02.mp4', 'The Wire', 1, 2],
    ['The_Wire/Season_1/The_Wire.S01E02.mp4', 'The Wire', 1, 2],
    ['The.Wire/Season.1/episode.S01.E02.mp4', 'The Wire', 1, 2],
    ['The Wire/The.Wire.S01.E02.mp4', 'The Wire', 1, 2],
    ['The.Wire.S01.E02-E03.mp4', 'The Wire', 1, 2],
    ['The_Wire/Season_1/The_Wire_S01E02.mp4', 'The Wire', 1, 2],
    ['The_Wire/Season_1/S01E02_720p.mp4', 'The Wire', 1, 2],
    ['The_Wire_S01_E02.mp4', 'The Wire', 1, 2],
  ])('reads the scene-style form %s (#302)', (path, title, season, episode) => {
    expect(parseMediaName(path, 'series')).toMatchObject({
      kind: 'episode',
      title,
      season,
      episode,
    });
  });

  it.each(['Show/BS01E02.mkv', 'Show/S01E02nd.mkv'])(
    'does not read an episode code inside a longer word: %s',
    (path) => {
      expect(parseMediaName(path, 'series').kind).toBe('unknown');
    },
  );

  it('reads the end of a range written after a dotted code', () => {
    expect(parseMediaName('Show/Show.S01.E02-E03.mkv', 'series').episodeEnd).toBe(3);
  });

  it.each(['Season.Finale', 'Season.01.Extended', 'The.Season.01'])(
    'keeps %s as a show name: only a bare season number is a season folder',
    (folder) => {
      expect(parseMediaName(`${folder}/Show.S01E02.mkv`, 'series').title).toBe(
        folder.replaceAll('.', ' '),
      );
    },
  );

  it('reads provider ids from the show folder', () => {
    expect(
      parseMediaName('Dark (2017) [tmdbid-70523]/Season 01/Dark S01E01.mkv', 'series'),
    ).toMatchObject({
      title: 'Dark',
      year: 2017,
      providerIds: { tmdb: '70523' },
    });
  });

  it('maps specials to season 0', () => {
    expect(parseMediaName('Show/Season 00/Show S00E01.mkv', 'series')).toMatchObject({
      season: 0,
      episode: 1,
    });
    expect(parseMediaName('Show/Specials/Some Special.mkv', 'series')).toMatchObject({
      kind: 'episode',
      title: 'Show',
      season: 0,
      episode: null,
    });
  });

  it.each(['Show/Random clip.mkv', 'Show/Show - 2011-11-15.mkv', 'Show/Show 042.mkv'])(
    'returns unknown for the unsupported form %s (still playable)',
    (name) => {
      expect(parseMediaName(name, 'series')).toMatchObject({ kind: 'unknown', season: null });
    },
  );

  it('uses the stem when nothing else names the episode', () => {
    expect(parseMediaName('S01E02.mkv', 'series')).toMatchObject({ title: 'S01E02', season: 1 });
  });
});

describe('isExtra', () => {
  it.each([
    'Matrix (1999)/extras/Making of.mkv',
    'Matrix (1999)/Behind The Scenes/clip.mkv',
    'Matrix (1999)/Matrix (1999)-trailer.mkv',
    'Matrix (1999)/Preview.sample.mkv',
    'Matrix (1999)/trailer.mp4',
    'Show/Season 01/Show S01E01_clip.mkv',
  ])('detects the extra %s', (path) => {
    expect(isExtra(path)).toBe(true);
  });

  it.each([
    'Matrix (1999)/Matrix (1999).mkv',
    'Show/Season 01/Show S01E01.mkv',
    'The Other.mkv',
    'Hot Clip (2019).mkv',
    'Shorts/A Short (2019).mkv',
  ])('keeps the regular file %s', (path) => {
    expect(isExtra(path)).toBe(false);
  });
});
