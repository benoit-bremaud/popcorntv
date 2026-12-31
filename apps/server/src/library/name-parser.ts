import type { LibraryKind, ProviderIds } from '@popcorntv/shared';

/**
 * Pure file-naming parser (ADR-0002) for the Plex / Jellyfin conventions listed in
 * `docs/architecture/specs/library-scan.md` § Technology and data variations.
 * Input is the path relative to the library root; nothing here touches the filesystem.
 */
export interface ParsedName {
  readonly kind: 'film' | 'episode' | 'unknown';
  /** Film title, or series title for an episode. */
  readonly title: string;
  readonly year: number | null;
  readonly season: number | null;
  readonly episode: number | null;
  readonly episodeEnd: number | null;
  readonly providerIds: ProviderIds;
  readonly edition: string | null;
  readonly part: number | null;
}

/** Jellyfin extras folder names; only honoured below the title folder (a top-level `Shorts/` is content). */
const EXTRA_FOLDERS = new Set([
  'behind the scenes',
  'deleted scenes',
  'interviews',
  'scenes',
  'samples',
  'shorts',
  'featurettes',
  'clips',
  'other',
  'extras',
  'trailers',
  'theme-music',
  'backdrops',
]);
/** Jellyfin extra suffixes: `-trailer`, `.sample`, `_clip`… (a space is not a separator: `Hot Clip.mkv` is a film). */
const EXTRA_SUFFIX =
  /[-._](trailer|sample|scene|clip|interview|behindthescenes|deleted|deletedscene|featurette|short|other|extra)$/i;
const EXTRA_STEM = /^(trailer|sample|theme)$/i;

const PROVIDER_TAG = /[[{](tmdb|imdb)(?:id)?-([a-z0-9]+)[\]}]/gi;
const EDITION_TAG = /\{edition-([^}]+)\}/i;
/** Jellyfin version suffix right after the year: `Title (1982) - Director's Cut`. */
const EDITION_SUFFIX = /^\s+-\s+(\S.*)$/;
/** Resolution-like labels are Jellyfin "versions" of the same cut, not editions. */
const RESOLUTION_LABEL = /^(\d{3,4}p|[48]k|uhd|hd|sd)$/i;
const PART_SUFFIX = /[ ._-](?:cd|dvd|part|pt|disc|disk)[ ._-]?(\d{1,3}|[a-d])$/i;
/** Lazy title up to the first `(year)`; `clean()` trims the space, so no `\s*` here (backtracking). */
const TITLE_YEAR = /^(.*?)\(((?:18|19|20)\d{2})\)/;
/** `Season 01`, and the scene-style `Season.01` / `Season_01`. */
const SEASON_FOLDER = /^season[\s._]*(\d+)$/i;
const SPECIALS_FOLDER = /^specials$/i;
/** `S01E02`, `S01.E02`; the edges are `\b` that also accept `_` (`Show_S01E02_720p`). */
const EPISODE_CODE = /(?<![a-z0-9])S(\d{1,2})[\s._]?E(\d{1,3})(?:-?E?(\d{1,3}))?(?![a-z0-9])/i;
const EPISODE_CODE_X = /\b(\d{1,2})x(\d{2,3})\b/i;

/** True for Plex / Jellyfin extras (spec extension 5b): folders and file suffixes. */
export function isExtra(relativePath: string): boolean {
  const segments = splitPath(relativePath);
  const stem = stripExtension(segments.at(-1) ?? '');
  const subFolders = segments.slice(1, -1);
  return (
    subFolders.some((folder) => EXTRA_FOLDERS.has(folder.toLowerCase())) ||
    EXTRA_SUFFIX.test(stem) ||
    EXTRA_STEM.test(stem)
  );
}

/** Parses a relative path according to the library kind; never throws. */
export function parseMediaName(relativePath: string, kind: LibraryKind): ParsedName {
  const segments = splitPath(relativePath);
  const stem = stripExtension(segments.at(-1) ?? '');
  const folders = segments.slice(0, -1);
  return kind === 'films' ? parseFilm(stem, folders) : parseEpisode(stem, folders);
}

function parseFilm(stem: string, folders: readonly string[]): ParsedName {
  const providerIds = { ...collectProviderIds(stem), ...collectProviderIds(folders.join('/')) };
  const tags = extractTags(stem);
  const fromStem = TITLE_YEAR.exec(tags.rest);
  const parent = folders.at(-1);
  const fromFolder = parent === undefined ? null : TITLE_YEAR.exec(stripTags(parent));
  const match = fromStem ?? fromFolder;
  const title = clean(match?.[1] ?? tags.rest);
  const year = match ? Number(match[2]) : null;
  const edition = tags.edition ?? editionAfter(tags.rest, fromStem);
  return {
    kind: 'film',
    title: title === '' ? stem : title,
    year,
    season: null,
    episode: null,
    episodeEnd: null,
    providerIds,
    edition,
    part: tags.part,
  };
}

function parseEpisode(stem: string, folders: readonly string[]): ParsedName {
  const tags = extractTags(stem);
  const parent = folders.at(-1);
  const seasonFolder = parent === undefined ? null : SEASON_FOLDER.exec(parent);
  const isSpecials = parent !== undefined && SPECIALS_FOLDER.test(parent);
  const showFolder = seasonFolder || isSpecials ? folders.at(-2) : parent;
  const show = showFolder === undefined ? null : TITLE_YEAR.exec(stripTags(showFolder));
  const showTitle = clean(show?.[1] ?? (showFolder === undefined ? '' : stripTags(showFolder)));
  const providerIds = collectProviderIds(showFolder ?? '');
  let folderSeason: number | null = null;
  if (isSpecials) folderSeason = 0;
  else if (seasonFolder) folderSeason = Number(seasonFolder[1]);
  const code = episodeCode(tags.rest) ?? { season: folderSeason, episode: null, episodeEnd: null };

  if (code.season === null) {
    return {
      kind: 'unknown',
      title: stem,
      year: null,
      season: null,
      episode: null,
      episodeEnd: null,
      providerIds,
      edition: null,
      part: tags.part,
    };
  }
  // The show folder is the Plex / Jellyfin source of truth; the file prefix is a fallback.
  const title = showTitle || clean(code.titleBefore ?? '') || stem;
  return {
    kind: 'episode',
    title,
    year: show ? Number(show[2]) : null,
    ...code,
    providerIds,
    edition: tags.edition,
    part: tags.part,
  };
}

interface EpisodeCode {
  readonly season: number | null;
  readonly episode: number | null;
  readonly episodeEnd: number | null;
  /** Text before the code, usually the show name again. */
  readonly titleBefore?: string;
}

/** `S01E02[-E03]` or the `1x02` fallback; a range ending before its start is dropped. */
function episodeCode(rest: string): EpisodeCode | null {
  const code = EPISODE_CODE.exec(rest);
  if (code) {
    const episode = Number(code[2]);
    const end = code[3] === undefined ? null : Number(code[3]);
    return {
      season: Number(code[1]),
      episode,
      episodeEnd: end !== null && end <= episode ? null : end,
      titleBefore: rest.slice(0, code.index),
    };
  }
  const codeX = EPISODE_CODE_X.exec(rest);
  if (!codeX) return null;
  return {
    season: Number(codeX[1]),
    episode: Number(codeX[2]),
    episodeEnd: null,
    titleBefore: rest.slice(0, codeX.index),
  };
}

interface Tags {
  readonly rest: string;
  readonly edition: string | null;
  readonly part: number | null;
}

/** Removes provider / edition / part tags from a stem and reports what they held. */
function extractTags(stem: string): Tags {
  let rest = stripTags(stem);
  const editionMatch = EDITION_TAG.exec(stem);
  const partMatch = PART_SUFFIX.exec(rest);
  if (partMatch) rest = rest.slice(0, partMatch.index);
  return {
    rest: rest.trim(),
    edition: editionMatch ? (editionMatch[1]?.trim() ?? null) : null,
    part: partMatch ? partNumber(partMatch[1] ?? '') : null,
  };
}

/** Jellyfin ` - Label` after the year of the file stem, unless it is a resolution label. */
function editionAfter(rest: string, fromStem: RegExpExecArray | null): string | null {
  if (!fromStem) return null;
  const tail = rest.slice(fromStem.index + fromStem[0].length);
  const label = clean(EDITION_SUFFIX.exec(tail)?.[1] ?? '');
  return label === '' || RESOLUTION_LABEL.test(label) ? null : label;
}

function collectProviderIds(text: string): ProviderIds {
  const ids: { tmdb?: string; imdb?: string } = {};
  for (const match of text.matchAll(PROVIDER_TAG)) {
    const provider = match[1]?.toLowerCase();
    const value = match[2];
    if (provider === 'tmdb' && value !== undefined) ids.tmdb = value;
    if (provider === 'imdb' && value !== undefined) ids.imdb = value;
  }
  return ids;
}

function partNumber(raw: string): number {
  const letter = raw.toLowerCase();
  // The accepted letter branch is exactly one ASCII code point.
  return /^[a-d]$/.test(letter) ? letter.codePointAt(0)! - 96 : Number(raw);
}

function stripTags(text: string): string {
  return text.replace(PROVIDER_TAG, '').replace(EDITION_TAG, '').trim();
}

function clean(text: string): string {
  const normalized = text.replace(/[._]+/g, ' ').replace(/\s+/g, ' ');
  let end = normalized.length;
  // Whitespace is now ASCII space. Walk the suffix once instead of retrying a regex at every start.
  while (end > 0 && (normalized[end - 1] === ' ' || normalized[end - 1] === '-')) end -= 1;
  return normalized.slice(0, end).trim();
}

function splitPath(relativePath: string): string[] {
  return relativePath.split(/[\\/]+/).filter((segment) => segment !== '');
}

function stripExtension(fileName: string): string {
  const dot = fileName.lastIndexOf('.');
  return dot > 0 ? fileName.slice(0, dot) : fileName;
}
