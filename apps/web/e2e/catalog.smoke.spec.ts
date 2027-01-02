import { expect, test, type Locator, type Page } from '@playwright/test';
import type {
  Account,
  AuthStatus,
  DiscoverDetails,
  Library,
  Media,
  MediaFolderList,
  NotificationList,
  PlaybackStart,
  Profile,
  StreamInfo,
  User,
} from '@popcorntv/shared';

// The API is mocked at the network layer: the smoke checks the built page, not the server.
const LIBRARY = {
  id: 'lib-1',
  name: 'Films',
  rootPath: '/media/films',
  kind: 'films',
} satisfies Library;
const META = {
  tmdbId: 1,
  overview: 'A synopsis.',
  releaseDate: null,
  runtimeMin: 120,
  voteCount: 10,
  cast: [],
  posterPath: null,
  backdropPath: null,
  fetchedAt: '2026-10-23T00:00:00.000Z',
};
const TITLES: readonly { id: string; title: string; genre: string; voteAverage: number }[] = [
  { id: 'heat', title: 'Heat', genre: 'Action', voteAverage: 8.3 },
  { id: 'alien', title: 'Alien', genre: 'Science Fiction', voteAverage: 8.1 },
];
const MEDIA = TITLES.map(({ id, title, genre, voteAverage }, index) => ({
  id,
  libraryId: 'lib-1',
  kind: 'film',
  title,
  year: null,
  relativePath: `${title}.mkv`,
  durationSec: 100,
  season: null,
  episode: null,
  episodeEnd: null,
  seriesId: null,
  providerIds: {},
  edition: null,
  part: null,
  streams: [],
  metadata: { ...META, tmdbId: index + 1, genres: [{ id: index + 1, name: genre }], voteAverage },
})) satisfies Media[];

const PROFILE = { id: 'default', name: 'Me', avatar: 'red' } satisfies Profile;
const OWNER = { id: 'u1', username: 'owner', role: 'owner' } satisfies User;
const EMPTY_NOTIFICATIONS: NotificationList = { items: [], unread: 0 };

/** Runs `step` on each item one after the other: the steps share one page, so they cannot run together. */
async function sequentially<T>(
  [item, ...rest]: readonly T[],
  step: (item: T) => Promise<void>,
): Promise<void> {
  if (item === undefined) return;
  await step(item);
  return sequentially(rest, step);
}

async function openCatalog(
  page: Page,
  notifications = EMPTY_NOTIFICATIONS,
  user: User = OWNER,
): Promise<void> {
  // Registered first so it matches last: an unmocked API call fails fast
  // instead of reaching a live server on :3000.
  await page.route('**/api/**', (route) => route.abort());
  await page.route('**/api/libraries', (route) => route.fulfill({ json: [LIBRARY] }));
  await page.route('**/api/libraries/lib-1/media', (route) => route.fulfill({ json: MEDIA }));
  // Since #10 the catalog opens for a profile: answer the picker and its progress load.
  await page.route('**/api/auth/status', (route) =>
    route.fulfill({ json: { setupRequired: false, user } satisfies AuthStatus }),
  );
  await page.route('**/api/profiles', (route) => route.fulfill({ json: [PROFILE] }));
  await page.route('**/api/version', (route) => route.fulfill({ json: { version: 'test' } }));
  await page.route(`**/api/profiles/${PROFILE.id}/progress`, (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route(`**/api/profiles/${PROFILE.id}/notifications`, (route) =>
    route.fulfill({ json: notifications }),
  );

  await page.goto('/');
  await page.getByRole('button', { name: 'Me', exact: true }).click();
}

test('a missing film sheet searches sources and remains distinct from library playback', async ({
  page,
}) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  await openCatalog(page);
  const movie: DiscoverDetails = {
    kind: 'movie',
    tmdbId: 603,
    title: 'Synthetic film',
    year: 2000,
    overview: '',
    voteAverage: 0,
    posterPath: null,
    mediaId: null,
    genres: [],
    cast: [],
  };
  await page.route('**/api/discover?*', (route) => route.fulfill({ json: [movie] }));
  await page.route('**/api/profiles/default/wishlist', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/discover/movie/603', (route) => route.fulfill({ json: movie }));
  await page.route('**/api/discover/movie/603/providers', (route) =>
    route.fulfill({ json: { link: null, offers: [] } }),
  );
  await page.route('**/api/profiles/default/providers', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/title-links/movie/603', (route) =>
    route.fulfill({ json: { url: null, editable: false } }),
  );
  let searches = 0;
  await page.route('**/api/profiles/default/retrieval/movies/603/search', (route) => {
    expect(route.request().method()).toBe('POST');
    expect(route.request().postData()).toBeNull();
    searches += 1;
    return route.fulfill({ json: { state: 'sources_found', candidateCount: 2, retryAtMs: 1000 } });
  });
  // No retrieval engine in this journey: the scheduler answers not_configured.
  const notConfigured = { state: 'not_configured', reason: null, retryAtMs: null };
  await page.route('**/api/profiles/default/retrieval/movies/603', (route) =>
    route.fulfill({ json: notConfigured }),
  );
  await page.route('**/api/profiles/default/retrieval/movies/603/readiness', (route) =>
    route.fulfill({ json: { ...notConfigured, fillRatio: 0 } }),
  );
  await page.route('**/api/profiles/default/retrieval/consumers/**', (route) =>
    route.fulfill({ status: 204 }),
  );
  await page.getByRole('button', { name: 'Discover', exact: true }).click();
  await page.getByRole('button', { name: 'Synthetic film (2000)' }).first().click();
  const sheet = page.getByRole('dialog', { name: 'Synthetic film' });
  const sources = sheet.getByText('Sources found. Playback readiness is checked separately.');
  // No engine, so no button that can never work (#605).
  const playback = sheet.getByRole('button', { name: 'Prepare playback' });
  await expect(sources).toBeVisible();
  await expect(playback).toHaveCount(0);
  await expect(sheet.getByRole('button', { name: 'Play in my library' })).toHaveCount(0);
  // The dev server's StrictMode doubles each search: the second opening adds as many as the first.
  const firstOpening = searches;
  await sheet.getByRole('button', { name: 'Close', exact: true }).click();
  await page.getByRole('button', { name: 'Synthetic film (2000)' }).first().click();
  await expect(sources).toBeVisible();
  await expect(playback).toHaveCount(0);
  expect(searches).toBe(2 * firstOpening);
  expect(errors).toEqual([]);
});

for (const username of ['qa-owner', 'long-owner-name-without-spaces']) {
  test(`the signed-in header fits on narrow screens for ${username}`, async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 740 });
    await openCatalog(page, undefined, { ...OWNER, username });

    const header = page.getByRole('banner');
    const profile = header.getByRole('button', { name: /Me.*switch profile/ });
    const bell = header.getByRole('button', { name: 'Notifications', exact: true });
    const account = header.locator('summary');
    await expect(account).toContainText(username);
    // The name is centred in its box (#650).
    const offCentre = await account.evaluate((element) => {
      const range = document.createRange();
      range.selectNode(element.lastChild ?? element);
      const [name, box] = [range.getBoundingClientRect(), element.getBoundingClientRect()];
      return Math.abs(name.top + name.bottom - box.top - box.bottom) / 2;
    });
    expect(offCentre).toBeLessThanOrEqual(1);
    await expect(bell).toHaveAttribute('aria-expanded', 'false');

    await sequentially([320, 390], async (viewportWidth) => {
      await page.setViewportSize({ width: viewportWidth, height: 740 });
      await sequentially([profile, bell, account], async (control) => {
        await expect(control).toBeVisible();
        const bounds = await control.evaluate((element) => {
          const { left, right, width, height } = element.getBoundingClientRect();
          return { left, right, width, height };
        });
        expect(bounds.left).toBeGreaterThanOrEqual(0);
        expect(bounds.right).toBeLessThanOrEqual(viewportWidth);
        expect(bounds.width).toBeGreaterThanOrEqual(44);
        expect(bounds.height).toBeGreaterThanOrEqual(44);
        await control.click({ trial: true });
      });

      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(viewportWidth);

      await account.click();
      const panel = header.locator('.account-panel');
      const signOut = panel.getByRole('button', { name: 'Sign out', exact: true });
      await expect(signOut).toBeVisible();
      const panelBounds = await panel.evaluate((element) => {
        const { left, right } = element.getBoundingClientRect();
        return { left, right };
      });
      expect(panelBounds.left).toBeGreaterThanOrEqual(0);
      expect(panelBounds.right).toBeLessThanOrEqual(viewportWidth);
      await signOut.click({ trial: true });
      await account.click();
    });
  });
}

const LONG_TITLE = `A newly available title: ${'LongTitle'.repeat(10)}`;
const NOTIFICATIONS: NotificationList = {
  items: [
    {
      id: 1,
      kind: 'movie',
      tmdbId: 1,
      title: LONG_TITLE,
      reason: 'library',
      providerId: null,
      providerName: null,
      createdAt: '2026-11-20T00:00:00Z',
      readAt: '2026-11-20T00:01:00Z',
    },
  ],
  unread: 0,
};

for (const state of ['empty', 'populated'] as const) {
  test(`the ${state} notification panel stays inside mobile and desktop viewports`, async ({
    page,
  }) => {
    const populated = state === 'populated';
    await page.setViewportSize({ width: 320, height: 844 });
    await openCatalog(page, populated ? NOTIFICATIONS : undefined);
    const bell = page.getByRole('button', { name: 'Notifications', exact: true });
    await bell.click();

    const panel = page.locator('#bell-panel');
    const content = populated
      ? panel.getByRole('button', { name: `${LONG_TITLE} is now in your library` })
      : panel.getByText('Nothing new on your list.');
    await expect(content).toBeVisible();

    await sequentially([320, 390, 639, 640, 768, 1280], async (width) => {
      await page.setViewportSize({ width, height: 844 });
      const bounds = await panel.evaluate((element) => {
        const { left, right } = element.getBoundingClientRect();
        return { left, right, scrollWidth: element.scrollWidth, clientWidth: element.clientWidth };
      });
      expect(bounds.left, `left edge at ${width}px`).toBeGreaterThanOrEqual(0);
      expect(bounds.right, `right edge at ${width}px`).toBeLessThanOrEqual(width);
      expect(bounds.scrollWidth, `panel overflow at ${width}px`).toBeLessThanOrEqual(
        bounds.clientWidth,
      );
      if (width >= 640) {
        const bellRight = await bell.evaluate((element) => element.getBoundingClientRect().right);
        expect(bounds.right, `bell alignment at ${width}px`).toBeCloseTo(bellRight);
      }
      expect(await content.evaluate((element) => element.scrollWidth)).toBeLessThanOrEqual(
        await content.evaluate((element) => element.clientWidth),
      );
    });
  });
}

test('the catalog grid renders from the API and opens a title', async ({ page }) => {
  await openCatalog(page);
  await expect(page.getByRole('heading', { name: 'Top rated' })).toBeVisible();
  await page.getByRole('group', { name: 'Type' }).getByRole('button', { name: 'Films' }).click();
  await page.getByRole('button', { name: 'A–Z' }).click();
  const grid = page.getByRole('region', { name: 'Films — A–Z' });
  await expect(grid.getByRole('button')).toHaveCount(2);

  const poster = grid.getByRole('button', { name: 'Heat' });
  await poster.click();
  const dialog = page.getByRole('dialog', { name: 'Heat' });
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(poster).toBeFocused();

  await poster.press('Enter');
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: 'Close' }).click();
  await expect(dialog).toBeHidden();
  await expect(poster).toBeFocused();
});

// #169: the browser Back closes the dialog instead of leaving the app.
test('Back closes the detail dialog and a reload on its entry shows the catalog', async ({
  page,
}) => {
  await openCatalog(page);
  const poster = page.getByRole('button', { name: 'Heat' }).first();
  const dialog = page.getByRole('dialog', { name: 'Heat' });

  await poster.click();
  await expect(dialog).toBeVisible();
  await page.goBack();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('heading', { name: 'Top rated' })).toBeVisible();

  // Closed by its button, the dialog goes back over its own entry: no stale entry stays.
  await poster.click();
  await dialog.getByRole('button', { name: 'Close' }).click();
  await expect(dialog).toBeHidden();
  await expect.poll(() => page.evaluate(() => history.state as unknown)).toBeNull();

  await poster.click();
  await expect(dialog).toBeVisible();
  await page.reload();
  // The picked profile is remembered (localStorage), so the catalog comes back at once.
  await expect(page.getByRole('heading', { name: 'Top rated' })).toBeVisible();
  await expect(dialog).toBeHidden();
  await expect.poll(() => page.evaluate(() => history.state as unknown)).toBeNull();
});

test('the catalog, title dialog, administration and 404 fit at 320 px', async ({ page }) => {
  const viewportWidth = 320;
  const owner = { ...OWNER, username: 'qa-owner' };
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.setViewportSize({ width: viewportWidth, height: 740 });
  await openCatalog(page, undefined, owner);
  const expectFits = () =>
    expect(page.locator('html')).toHaveJSProperty('scrollWidth', viewportWidth);

  async function expectRegionFits(region: Locator): Promise<void> {
    const bounds = await region.evaluate((element) => {
      const { left, right } = element.getBoundingClientRect();
      return { left, right, scrollWidth: element.scrollWidth, clientWidth: element.clientWidth };
    });
    expect(bounds.left).toBeGreaterThanOrEqual(0);
    expect(bounds.right).toBeLessThanOrEqual(viewportWidth);
    expect(bounds.scrollWidth).toBeLessThanOrEqual(bounds.clientWidth);
  }

  await test.step('catalog', async () => {
    await expect(page.getByRole('heading', { name: 'Top rated' })).toBeVisible();
    await expectFits();
  });

  await test.step('title dialog', async () => {
    await page.getByRole('button', { name: 'Heat', exact: true }).first().click();
    const dialog = page.getByRole('dialog', { name: 'Heat' });
    await expect(dialog).toBeVisible();
    await expectRegionFits(dialog);
    await expectFits();
    await dialog.getByRole('button', { name: 'Close', exact: true }).click();
  });

  await test.step('administration', async () => {
    const account: Account = {
      ...owner,
      createdAt: '2026-11-20T00:00:00Z',
      lastLoginAt: null,
      activeSessions: 1,
      resetPending: false,
    };
    await page.route('**/api/users', (route) => route.fulfill({ json: [account] }));
    await page.route('**/api/invitations', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/auth/events', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/libraries/folders', (route) =>
      route.fulfill({ json: { root: '/media', folders: [] } satisfies MediaFolderList }),
    );
    const summary = page.getByRole('banner').locator('summary');
    await summary.click();
    await page.getByRole('button', { name: 'Administration', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Administration' })).toBeVisible();
    await expect(
      page.getByRole('list', { name: 'Accounts' }).getByText(owner.username),
    ).toBeVisible();
    await expectRegionFits(page.getByRole('region', { name: 'Administration' }));
    await expectFits();
  });

  await test.step('404 page', async () => {
    await page.goto('/404.html');
    await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible();
    await expectRegionFits(page.getByRole('main'));
    await expectFits();
  });
});

// #615: in a window wider than 16:9 the picture and the native controls went below the edge.
test('the playing video and its controls stay inside the window', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 937 });
  await openCatalog(page);
  // Only a title with a video stream offers Play: answer one, then load the catalog again.
  const streams = [
    { type: 'video', codec: 'vp8', width: 32, height: 18, language: null },
  ] satisfies StreamInfo[];
  await page.route('**/api/libraries/lib-1/media', (route) =>
    route.fulfill({ json: MEDIA.map((media) => ({ ...media, streams })) }),
  );
  await page.reload();
  const start: PlaybackStart = {
    mode: 'direct',
    url: '/api/media/heat/file',
    mime: 'video/webm',
    startSec: 0,
    offsetSec: 0,
  };
  await page.route('**/api/playback/sessions', (route) => route.fulfill({ json: start }));
  await page.route('**/api/media/heat/file', (route) =>
    route.fulfill({ path: 'e2e/fixtures/red-16x9.webm', contentType: 'video/webm' }),
  );
  await page.route('**/api/profiles/default/media/heat/progress', (route) =>
    route.fulfill({ status: 204 }),
  );
  await page.getByRole('button', { name: 'Heat', exact: true }).first().click();
  await page
    .getByRole('dialog', { name: 'Heat', exact: true })
    .getByRole('button', { name: /Play/ })
    .click();

  const player = page.getByRole('dialog', { name: 'Playing Heat' });
  const video = player.locator('video');
  await expect
    .poll(() => video.evaluate((element: HTMLVideoElement) => element.videoWidth))
    .toBe(32);
  await expect(video).toHaveCSS('object-fit', 'contain');
  await sequentially(
    [
      { width: 1920, height: 937 },
      { width: 844, height: 390 },
      { width: 390, height: 844 },
    ],
    async (viewport) => {
      await page.setViewportSize(viewport);
      const box = await video.evaluate((element) => {
        const { top, right, bottom, left } = element.getBoundingClientRect();
        return { top, right, bottom, left };
      });
      const label = `${viewport.width}x${viewport.height}`;
      expect(box, label).toEqual({
        top: 0,
        left: 0,
        right: viewport.width,
        bottom: viewport.height,
      });
      await expect(player, label).toHaveJSProperty('scrollHeight', viewport.height);
    },
  );
});

test('the next episode button stays off the native controls (#648)', async ({ page }) => {
  await openCatalog(page);
  const streams = [
    { type: 'video', codec: 'vp8', width: 32, height: 18, language: null },
  ] satisfies StreamInfo[];
  const [heat] = MEDIA;
  if (heat === undefined) throw new Error('no title');
  const series: Media = { ...heat, id: 'show', kind: 'series', title: 'Show', relativePath: null };
  const episodes = [1, 2].map((episode): Media => ({
    ...heat,
    id: `e${episode}`,
    kind: 'episode',
    title: 'An episode with a rather long title that has to wrap on a phone',
    seriesId: 'show',
    season: 1,
    episode,
    streams,
    metadata: null,
  }));
  await page.route('**/api/libraries/lib-1/media', (route) =>
    route.fulfill({ json: [series, ...episodes] }),
  );
  await page.reload();
  const start: PlaybackStart = {
    mode: 'direct',
    url: '/api/media/e1/file',
    mime: 'video/webm',
    startSec: 0,
    offsetSec: 0,
  };
  await page.route('**/api/playback/sessions', (route) => route.fulfill({ json: start }));
  await page.route('**/api/media/e1/file', (route) =>
    route.fulfill({ path: 'e2e/fixtures/red-16x9.webm', contentType: 'video/webm' }),
  );
  await page.route('**/api/profiles/default/media/e1/progress', (route) =>
    route.fulfill({ status: 204 }),
  );
  await page.getByRole('button', { name: 'Show', exact: true }).first().click();
  await page.getByRole('button', { name: '▶ Play S1 E1' }).click();

  // The film lasts a fraction of a second: its end brings the button.
  const next = page.getByRole('button', { name: /^Next episode/ });
  await expect(next).toBeVisible();
  await sequentially(
    [
      { width: 1920, height: 937 },
      { width: 1280, height: 720 },
      { width: 844, height: 390 },
      { width: 390, height: 844 },
    ],
    async (viewport) => {
      await page.setViewportSize(viewport);
      const label = `${viewport.width}x${viewport.height}`;
      const button = await next.boundingBox();
      const close = await page.getByRole('button', { name: 'Close player' }).boundingBox();
      if (button === null || close === null) throw new Error(`hidden at ${label}`);
      expect(button.x, label).toBeGreaterThanOrEqual(0);
      expect(button.x + button.width, label).toBeLessThanOrEqual(viewport.width);
      expect(button.y, label).toBeGreaterThanOrEqual(close.y + close.height);
      // Clear of the lower half, where the volume, full screen and menu controls open.
      expect(button.y + button.height, label).toBeLessThan(viewport.height / 2);
    },
  );
});

test('the page stays still behind an open dialog (#662)', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 400 });
  await openCatalog(page);
  await page.route('**/api/discover/movie/1/providers', (route) =>
    route.fulfill({ json: { link: null, offers: [] } }),
  );
  await page.route('**/api/title-links/movie/1', (route) =>
    route.fulfill({ json: { url: null, editable: false } }),
  );
  const scrollY = () => page.evaluate(() => window.scrollY);
  const poster = page.getByRole('button', { name: 'Heat', exact: true }).last();
  await poster.click();
  await expect(page.getByRole('dialog', { name: 'Heat' })).toBeVisible();
  const before = await scrollY();
  expect(before).toBeGreaterThan(300);
  await page.mouse.move(20, 200);
  await page.mouse.wheel(0, -300);
  await page.waitForTimeout(300);
  expect(await scrollY()).toBe(before);

  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(await scrollY()).toBe(before);
  await page.mouse.wheel(0, -300);
  await expect.poll(scrollY).toBeLessThan(before);
});

test('catalog controls are 44 px high and posters carry their title (#379, #382)', async ({
  page,
}) => {
  await openCatalog(page);
  await page.route('**/api/libraries/lib-1/media', (route) =>
    route.fulfill({
      json: MEDIA.map((media) => ({
        ...media,
        metadata: { ...media.metadata, posterPath: '/poster.jpg' },
      })),
    }),
  );
  await page.route('**/api/artwork/**', (route) =>
    route.fulfill({
      contentType: 'image/svg+xml',
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="2" height="3"/>',
    }),
  );
  await page.reload();
  const caption = page.locator('.poster-title', { hasText: 'Alien' }).first();
  await sequentially(['Catalog tabs', 'Catalog filters'], async (name) => {
    await expect(page.getByRole('navigation', { name, exact: true })).toBeVisible();
  });
  await caption.click();
  await expect(page.getByRole('dialog', { name: 'Alien' })).toBeVisible();
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: 'Films', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Top rated', exact: true })).toBeVisible();
  const small = await page
    .locator('main :is(.button, .chip, .tab, .search__input)')
    .evaluateAll((controls) =>
      controls
        .map((control) => ({
          name: control.textContent,
          height: Math.round(control.getBoundingClientRect().height),
        }))
        .filter(({ height }) => height < 44),
    );
  expect(small).toEqual([]);
});
