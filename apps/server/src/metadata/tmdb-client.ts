import { z } from 'zod';
import { WATCH_OFFER_TYPES } from '@popcorntv/shared';
import type { WatchProviders } from '@popcorntv/shared';

/**
 * TMDB v3 client — the single HTTP egress of the server (component diagram, ADR-0003).
 * `fetch` is injected so tests assert URLs and headers without opening a socket. A request
 * carries a title and a year, a provider id, a TMDB id or list name, or a viewer's Discover
 * search text, never who asks (data-flow 06); the key travels in the `Authorization` header
 * and never appears in an error.
 */

/** What TMDB calls a movie or a TV series; a films library searches movies, a series library TV. */
export type TmdbKind = 'movie' | 'tv';

/** One search / find result reduced to what the matcher needs. */
export interface TmdbCandidate {
  readonly id: number;
  /** Release year (movie) or first-air year (TV), null when TMDB has no date. */
  readonly year: number | null;
}

/** A billed cast member as TMDB returns it. */
export interface TmdbCastMember {
  readonly name: string;
  readonly character: string;
  readonly profile_path: string | null;
  readonly order: number;
}

/** Movie or TV details with credits, normalised to one shape by the response schemas. */
export interface TmdbTitleDetails {
  readonly id: number;
  /** Movie external identity, present only when the provider explicitly supplies it. */
  readonly imdbId?: string | null;
  readonly originalLanguage?: string | null;
  readonly title: string;
  readonly overview: string;
  readonly genres: readonly { readonly id: number; readonly name: string }[];
  /** `release_date` or `first_air_date`, empty when unknown. */
  readonly date: string;
  /** `runtime` (movie) or the first `episode_run_time` (TV), null when absent. */
  readonly runtimeMin: number | null;
  readonly vote_average: number;
  readonly vote_count: number;
  readonly poster_path: string | null;
  readonly backdrop_path: string | null;
  readonly cast: readonly TmdbCastMember[];
}

/** One episode of a season payload. */
export interface TmdbEpisode {
  readonly episode_number: number;
  readonly name: string;
  readonly overview: string;
  readonly still_path: string | null;
  readonly air_date: string | null;
  readonly runtime: number | null;
  readonly vote_average: number;
  readonly vote_count: number;
}

/** A list or search row reduced to what Discover shows (UC26, ADR-0020). */
export interface TmdbSummary {
  readonly kind: TmdbKind;
  readonly id: number;
  readonly title: string;
  /** Release (movie) or first-air (TV) year, null when TMDB has no date. */
  readonly year: number | null;
  readonly overview: string;
  readonly vote_average: number;
  readonly poster_path: string | null;
}

/** The French watch providers of a title (spec where-to-watch R1), the shared contract. */
export type TmdbWatchProviders = WatchProviders;

/** The Discover lists (spec discover-wishlist R1). */
export type TmdbList = 'trending' | 'popular';

/** The operations UC2 and UC26 need; the metadata service and Discover depend on this, tests inject a fake. */
export interface TmdbClient {
  /** `/search/movie` or `/search/tv`; `year` filters the release / first-air year when set. */
  search(kind: TmdbKind, title: string, year: number | null): Promise<readonly TmdbCandidate[]>;
  /** `/find/{imdbId}` — the movie or TV results depending on `kind`. */
  findByImdb(kind: TmdbKind, imdbId: string): Promise<readonly TmdbCandidate[]>;
  /** `/movie/{id}` or `/tv/{id}` with `append_to_response=credits`. */
  details(kind: TmdbKind, id: number, signal?: AbortSignal): Promise<TmdbTitleDetails>;
  /** `/tv/{id}/season/{n}`. */
  season(seriesId: number, season: number): Promise<readonly TmdbEpisode[]>;
  /** `/trending/{kind}/week` or `/{kind}/popular`, first page. */
  list(list: TmdbList, kind: TmdbKind): Promise<readonly TmdbSummary[]>;
  /** `/search/multi`, films and series only (people dropped). */
  searchTitles(query: string): Promise<readonly TmdbSummary[]>;
  /** `/{kind}/{id}/watch/providers`, the `FR` region only (spec where-to-watch R2). */
  watchProviders(kind: TmdbKind, id: number): Promise<TmdbWatchProviders>;
  /** Image bytes for a TMDB path (`/abc.jpg`) at a size (`w500`); base URL from `/configuration`. */
  image(path: string, size: string): Promise<Uint8Array>;
}

/**
 * Thrown when TMDB answers an error status (after the single 429 retry). Some statuses are
 * synthetic: `0` when TMDB cannot be reached (network failure, timeout, abort), `200` for a
 * payload that is not JSON or that the schemas reject, `400` for an image path or image base
 * URL refused before any request, and `413` for an image over `IMAGE_MAX_BYTES`. `cause` keeps
 * the underlying error for the log.
 */
export class TmdbRequestError extends Error {
  constructor(
    readonly path: string,
    readonly status: number,
    cause?: unknown,
  ) {
    super(`TMDB ${path} answered ${status}`, cause === undefined ? undefined : { cause });
    this.name = 'TmdbRequestError';
  }
}

/** What `createTmdbClient` needs; `fetch` and `delay` are the boundaries tests replace. */
export interface TmdbClientOptions {
  readonly apiKey: string;
  readonly language: string;
  readonly fetch: typeof globalThis.fetch;
  /** Waits `ms` before the 429 retry; tests pass a no-op. */
  readonly delay?: (ms: number) => Promise<void>;
}

const API_BASE = 'https://api.themoviedb.org/3';
/** TMDB answers in well under a second; a hung socket must not stall a whole run. */
const REQUEST_TIMEOUT_MS = 15_000;
/** `Retry-After` is honoured up to this; a longer wait is better reported as a failure. */
const RETRY_AFTER_CAP_S = 10;
/** Only TMDB-shaped image paths may become a URL (ADR-0003 § 4). */
const IMAGE_PATH = /^\/[A-Za-z0-9]+\.(?:jpg|png)$/;
/** The image CDN TMDB announces; any other configured host is refused (no open fetch). */
const IMAGE_HOST = 'image.tmdb.org';
/** A w1280 backdrop weighs ~500 KB; anything near this is not an image we want on disk. */
export const IMAGE_MAX_BYTES = 10 * 1024 * 1024;
/** Upper bounds on provider strings so a hostile payload cannot bloat a row. */
const TEXT_MAX = 10_000;
const NAME_MAX = 500;

const nullableString = z.string().max(NAME_MAX).nullable().optional();

const candidateList = z.array(
  z.object({
    id: z.number().int(),
    release_date: nullableString,
    first_air_date: nullableString,
  }),
);
const searchResponse = z.object({ results: candidateList });
const findResponse = z.object({ movie_results: candidateList, tv_results: candidateList });

const castList = z
  .array(
    z.object({
      name: z.string().max(NAME_MAX),
      character: z.string().max(NAME_MAX).optional().default(''),
      profile_path: nullableString,
      order: z.number().int().optional().default(0),
    }),
  )
  .optional()
  .default([]);
const genreList = z
  .array(z.object({ id: z.number().int(), name: z.string().max(NAME_MAX) }))
  .default([]);
const detailsCommon = {
  id: z.number().int(),
  original_language: z
    .string()
    .regex(/^[a-z]{2,3}$/)
    .nullable()
    // log: n/a — malformed optional language is unknown, not an invented audio guarantee
    .catch(null)
    .optional(),
  overview: z.string().max(TEXT_MAX).optional().default(''),
  genres: genreList,
  vote_average: z.number().optional().default(0),
  vote_count: z.number().int().optional().default(0),
  poster_path: nullableString,
  backdrop_path: nullableString,
  credits: z.object({ cast: castList }).optional(),
};
const movieDetails = z.object({
  ...detailsCommon,
  title: z.string().max(NAME_MAX),
  release_date: nullableString,
  runtime: z.number().int().nullable().optional(),
  imdb_id: z
    .string()
    .regex(/^tt[0-9]{7,10}$/)
    .nullable()
    // log: n/a — Zod normalizes an unusable optional external ID; movie details remain available
    .catch(null)
    .optional(),
});
const tvDetails = z.object({
  ...detailsCommon,
  name: z.string().max(NAME_MAX),
  first_air_date: nullableString,
  episode_run_time: z.array(z.number().int()).optional().default([]),
});
const seasonResponse = z.object({
  episodes: z.array(
    z.object({
      episode_number: z.number().int(),
      name: z.string().max(NAME_MAX).optional().default(''),
      overview: z.string().max(TEXT_MAX).optional().default(''),
      still_path: nullableString,
      air_date: nullableString,
      runtime: z.number().int().nullable().optional(),
      vote_average: z.number().optional().default(0),
      vote_count: z.number().int().optional().default(0),
    }),
  ),
});
const summaryRow = z.object({
  id: z.number().int(),
  media_type: z.string().max(NAME_MAX).optional(),
  title: z.string().max(NAME_MAX).optional(),
  name: z.string().max(NAME_MAX).optional(),
  release_date: nullableString,
  first_air_date: nullableString,
  overview: z.string().max(TEXT_MAX).optional().default(''),
  vote_average: z.number().optional().default(0),
  poster_path: nullableString,
});
const summaryResponse = z.object({ results: z.array(summaryRow) });

/** A row as `kind`, or null when it is neither a movie nor a series (a person) or untitled. */
function toSummary(row: z.infer<typeof summaryRow>, kind: string | undefined): TmdbSummary | null {
  if (kind !== 'movie' && kind !== 'tv') return null;
  const title = (kind === 'movie' ? row.title : row.name) ?? '';
  if (title === '') return null;
  return {
    kind,
    id: row.id,
    title,
    year: toCandidate(row).year,
    overview: row.overview,
    vote_average: row.vote_average,
    poster_path: row.poster_path ?? null,
  };
}

/** Drops the rows `toSummary` refused. */
function summaries(rows: readonly (TmdbSummary | null)[]): readonly TmdbSummary[] {
  return rows.filter((row): row is TmdbSummary => row !== null);
}

const providerList = z
  .array(
    z.object({
      provider_id: z.number().int(),
      provider_name: z.string().max(NAME_MAX),
      logo_path: nullableString,
      display_priority: z.number().nullable().optional(),
    }),
  )
  .optional()
  .default([]);
const watchRegion = z.object({
  link: z.string().max(NAME_MAX).nullable().optional(),
  flatrate: providerList,
  free: providerList,
  ads: providerList,
  rent: providerList,
  buy: providerList,
});
const watchResponse = z.object({ results: z.object({ FR: watchRegion.optional() }) });
/** The only host an offer may send a viewer to (ADR-0029): a hostile payload cannot set another. */
const WATCH_HOST = 'www.themoviedb.org';

/** `link` when it is an `https://www.themoviedb.org/...` URL, else null. */
function watchLink(link: string | null | undefined): string | null {
  if (link === undefined || link === null || !URL.canParse(link)) return null;
  const url = new URL(link);
  return url.protocol === 'https:' && url.hostname === WATCH_HOST ? url.toString() : null;
}

/**
 * The FR entry as offers grouped in `WATCH_OFFER_TYPES` order, each by display priority. No
 * safe link means no offer: every offer opens that link (ADR-0029).
 */
function toWatchProviders(region: z.infer<typeof watchRegion> | undefined): TmdbWatchProviders {
  const link = watchLink(region?.link);
  if (region === undefined || link === null) return { link: null, offers: [] };
  const offers = WATCH_OFFER_TYPES.flatMap((type) =>
    [...region[type]]
      .sort((a, b) => (a.display_priority ?? 0) - (b.display_priority ?? 0))
      .map((row) => ({
        providerId: row.provider_id,
        name: row.provider_name,
        logoPath: row.logo_path ?? null,
        type,
      })),
  );
  return { link, offers };
}

const configurationResponse = z.object({
  images: z.object({ secure_base_url: z.url() }),
});

/** The announced image base URL, or null unless it is `https://image.tmdb.org/...`. */
function pinnedImageBase(announced: string): string | null {
  const url = new URL(announced);
  return url.protocol === 'https:' && url.hostname === IMAGE_HOST ? url.toString() : null;
}

type CandidateRow = z.infer<typeof candidateList>[number];

function toCandidate(row: CandidateRow): TmdbCandidate {
  const date = row.release_date ?? row.first_air_date ?? '';
  const year = Number.parseInt(date.slice(0, 4), 10);
  return { id: row.id, year: Number.isNaN(year) ? null : year };
}

type CastRow = z.infer<typeof castList>[number];

function normaliseCast(cast: readonly CastRow[]): readonly TmdbCastMember[] {
  return cast.map((member) => ({ ...member, profile_path: member.profile_path ?? null }));
}

/**
 * Reads a body chunk by chunk and returns its bytes, or null (stream cancelled) as soon as
 * more than `limit` bytes arrived, so an oversized image never sits in memory whole.
 * Recursion rather than a loop: no `await` in a loop (Sonar S9382) and no `.then()` chain.
 */
async function readCapped(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  limit: number,
  chunks: Uint8Array[] = [],
  total = 0,
): Promise<Uint8Array | null> {
  const { done, value } = await reader.read();
  if (done) {
    const bytes = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return bytes;
  }
  const size = total + value.byteLength;
  if (size > limit) {
    await reader.cancel();
    return null;
  }
  chunks.push(value);
  return readCapped(reader, limit, chunks, size);
}

/**
 * Builds the real client over `fetch`; one instance per server, no state but the image base
 * URL (read lazily from `/configuration` on the first image download, cached for the
 * client's life, forgotten when that call fails).
 */
export function createTmdbClient(options: TmdbClientOptions): TmdbClient {
  const delay = options.delay ?? ((ms) => new Promise((done) => setTimeout(done, ms)));
  let imageBaseUrl: Promise<z.infer<typeof configurationResponse>> | null = null;
  // Tail of the request queue: every call of this client, whatever the library, waits for
  // the previous one, so one request at most is in flight server-wide (ADR-0003 § 5). The
  // 429 wait happens outside the queue so it does not hold the slot.
  let tail: Promise<void> = Promise.resolve();

  async function serial<T>(task: () => Promise<T>): Promise<T> {
    const previous = tail;
    let release: () => void = () => undefined;
    tail = new Promise<void>((done) => {
      release = done;
    });
    try {
      await previous;
      return await task();
    } finally {
      release();
    }
  }

  /** `fetch` whose network failure, timeout or abort becomes `TmdbRequestError(path, 0)` (#179). */
  async function reach(path: string, url: URL | string, init: RequestInit): Promise<Response> {
    try {
      return await options.fetch(url, init);
    } catch (error) {
      throw new TmdbRequestError(path, 0, error);
    }
  }

  async function request(
    path: string,
    params: Record<string, string>,
    retried = false,
    parent?: AbortSignal,
  ): Promise<unknown> {
    const url = new URL(`${API_BASE}${path}`);
    for (const [key, value] of Object.entries({ ...params, language: options.language })) {
      url.searchParams.set(key, value);
    }
    const outcome = await serial(async (): Promise<{ retryAfter: number } | { body: unknown }> => {
      if (parent?.aborted) throw new TmdbRequestError(path, 0);
      const response = await reach(path, url, {
        headers: { Authorization: `Bearer ${options.apiKey}`, Accept: 'application/json' },
        signal: parent
          ? AbortSignal.any([parent, AbortSignal.timeout(REQUEST_TIMEOUT_MS)])
          : AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      });
      if (response.status === 429 && !retried) {
        const retryAfter = Number.parseInt(response.headers.get('retry-after') ?? '1', 10);
        await response.body?.cancel(); // Release the connection before waiting.
        return { retryAfter: Number.isNaN(retryAfter) ? 1 : retryAfter };
      }
      if (!response.ok) {
        await response.body?.cancel();
        throw new TmdbRequestError(path, response.status);
      }
      try {
        return { body: await response.json() };
      } catch (error) {
        // Not JSON: an unexpected shape like a schema miss; a timeout or reset mid-body is
        // TMDB unreachable (#179).
        throw new TmdbRequestError(path, error instanceof SyntaxError ? 200 : 0, error);
      }
    });
    if ('body' in outcome) return outcome.body;
    await delay(Math.min(outcome.retryAfter, RETRY_AFTER_CAP_S) * 1000);
    return request(path, params, true, parent);
  }

  /** `/configuration` is read on the first image of the client's life, then memoised. */
  async function imageBase(): Promise<string> {
    const pending = (imageBaseUrl ??= parsed('/configuration', {}, configurationResponse));
    try {
      const base = pinnedImageBase((await pending).images.secure_base_url);
      if (base === null) throw new TmdbRequestError('/configuration', 400);
      return base;
    } catch (error) {
      // A failed configuration call must not poison later runs; only forget our own promise.
      if (imageBaseUrl === pending) imageBaseUrl = null;
      throw error;
    }
  }

  async function parsed<T>(
    path: string,
    params: Record<string, string>,
    schema: z.ZodType<T>,
    signal?: AbortSignal,
  ): Promise<T> {
    const result = schema.safeParse(await request(path, params, false, signal));
    // 200 with an unexpected shape: reported as a request failure (spec 5a), not a crash.
    if (!result.success) throw new TmdbRequestError(path, 200);
    return result.data;
  }

  return {
    async search(kind, title, year) {
      const params: Record<string, string> = { query: title, include_adult: 'false' };
      if (year !== null) params[kind === 'movie' ? 'year' : 'first_air_date_year'] = String(year);
      const body = await parsed(`/search/${kind}`, params, searchResponse);
      return body.results.map(toCandidate);
    },

    async findByImdb(kind, imdbId) {
      const body = await parsed(
        `/find/${encodeURIComponent(imdbId)}`,
        { external_source: 'imdb_id' },
        findResponse,
      );
      return (kind === 'movie' ? body.movie_results : body.tv_results).map(toCandidate);
    },

    async details(kind, id, signal) {
      const params = { append_to_response: 'credits' };
      if (kind === 'movie') {
        const body = await parsed(`/movie/${id}`, params, movieDetails, signal);
        return {
          id: body.id,
          ...(body.imdb_id === undefined ? {} : { imdbId: body.imdb_id }),
          ...(body.original_language === undefined
            ? {}
            : { originalLanguage: body.original_language }),
          title: body.title,
          overview: body.overview,
          genres: body.genres,
          date: body.release_date ?? '',
          runtimeMin: body.runtime ?? null,
          vote_average: body.vote_average,
          vote_count: body.vote_count,
          poster_path: body.poster_path ?? null,
          backdrop_path: body.backdrop_path ?? null,
          cast: normaliseCast(body.credits?.cast ?? []),
        };
      }
      const body = await parsed(`/tv/${id}`, params, tvDetails, signal);
      return {
        id: body.id,
        ...(body.original_language === undefined
          ? {}
          : { originalLanguage: body.original_language }),
        title: body.name,
        overview: body.overview,
        genres: body.genres,
        date: body.first_air_date ?? '',
        runtimeMin: body.episode_run_time[0] ?? null,
        vote_average: body.vote_average,
        vote_count: body.vote_count,
        poster_path: body.poster_path ?? null,
        backdrop_path: body.backdrop_path ?? null,
        cast: normaliseCast(body.credits?.cast ?? []),
      };
    },

    async season(seriesId, season) {
      const body = await parsed(`/tv/${seriesId}/season/${season}`, {}, seasonResponse);
      return body.episodes.map((episode) => ({
        ...episode,
        still_path: episode.still_path ?? null,
        air_date: episode.air_date ?? null,
        runtime: episode.runtime ?? null,
      }));
    },

    async list(list, kind) {
      const path = list === 'trending' ? `/trending/${kind}/week` : `/${kind}/popular`;
      const body = await parsed(path, {}, summaryResponse);
      return summaries(body.results.map((row) => toSummary(row, kind)));
    },

    async searchTitles(query) {
      const params = { query, include_adult: 'false' };
      const body = await parsed('/search/multi', params, summaryResponse);
      return summaries(body.results.map((row) => toSummary(row, row.media_type)));
    },

    async watchProviders(kind, id) {
      const body = await parsed(`/${kind}/${id}/watch/providers`, {}, watchResponse);
      return toWatchProviders(body.results.FR);
    },

    async image(path, size) {
      if (!IMAGE_PATH.test(path)) throw new TmdbRequestError('/image', 400);
      const base = await imageBase();
      const bytes = await serial(async () => {
        // No redirect: the pinned host must be the one that serves the bytes.
        const response = await reach(`/image${path}`, `${base}${size}${path}`, {
          redirect: 'error',
          signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
        });
        const announced = Number(response.headers.get('content-length') ?? 0);
        if (!response.ok || announced > IMAGE_MAX_BYTES) {
          await response.body?.cancel();
          throw new TmdbRequestError(`/image${path}`, response.ok ? 413 : response.status);
        }
        // The header may lie or be absent: count the bytes as they arrive, stop past the cap.
        return response.body ? readCapped(response.body.getReader(), IMAGE_MAX_BYTES) : null;
      });
      if (bytes === null) throw new TmdbRequestError(`/image${path}`, 413);
      return bytes;
    },
  };
}
