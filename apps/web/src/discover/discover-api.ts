import {
  loadDiscover,
  loadDiscoverDetails,
  loadWatchProviders,
  loadWishlist,
  searchDiscover,
  setWishlisted,
  loadTitleLink,
  saveTitleLink,
  searchMovieSources,
} from '../api.js';
import type { TitleLinkApi } from './TitleLink.js';
import { moviePlaybackApi } from '../playback/movie-playback.js';
import type { MoviePlaybackApi } from '../playback/movie-playback.js';

/** The server calls of UC26; the page and the sheet take it as a prop so tests inject fakes. */
export interface DiscoverApi {
  readonly playback?: MoviePlaybackApi;
  readonly list: typeof loadDiscover;
  readonly search: typeof searchDiscover;
  readonly details: typeof loadDiscoverDetails;
  readonly wishlist: typeof loadWishlist;
  readonly setWishlisted: typeof setWishlisted;
  readonly providers: typeof loadWatchProviders;
  readonly titleLink: TitleLinkApi;
  readonly sources: typeof searchMovieSources;
}

export const discoverApi: DiscoverApi = {
  playback: moviePlaybackApi,
  list: loadDiscover,
  search: searchDiscover,
  details: loadDiscoverDetails,
  wishlist: loadWishlist,
  setWishlisted,
  providers: loadWatchProviders,
  titleLink: { load: loadTitleLink, save: saveTitleLink },
  sources: searchMovieSources,
};
