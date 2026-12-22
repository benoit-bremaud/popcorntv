import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, resolve, sep } from 'node:path';
import { fileURLToPath, URL } from 'node:url';
import { activeFrenchFrame, hasEnded } from './player-spike.mjs';

const web = fileURLToPath(new URL('../apps/web/dist/', import.meta.url));
const webRequire = createRequire(new URL('../apps/web/package.json', import.meta.url));
const movie = {
  kind: 'movie',
  tmdbId: 603,
  title: 'Fixture movie',
  year: 2000,
  overview: '',
  voteAverage: 0,
  posterPath: null,
  mediaId: null,
  genres: [],
  cast: [],
};

/** Only discovery is seeded. The browser sends retrieval and session requests through Fastify. */
export async function playSheet(app, origin, cookie, profile, peer, delivered, total) {
  const { chromium } = webRequire('@playwright/test');
  const browser = await chromium.launch({
    headless: true,
    args: ['--autoplay-policy=no-user-gesture-required'],
  });
  try {
    const context = await browser.newContext();
    await context.addCookies([
      {
        name: 'pctv_session',
        value: cookie.split('=')[1],
        url: origin,
        httpOnly: true,
        sameSite: 'Lax',
      },
    ]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.name));
    let opened = false;
    let segment = false;
    await page.route('**/*', async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin) return route.abort();
      const path = url.pathname;
      if (path === '/api/discover') return route.fulfill({ json: [movie] });
      if (path === '/api/discover/movie/603') return route.fulfill({ json: movie });
      if (path === '/api/discover/movie/603/providers')
        return route.fulfill({ json: { link: null, offers: [] } });
      if (!path.startsWith('/api/')) {
        const file = resolve(web, '.' + (path === '/' ? '/index.html' : path));
        assert(file.startsWith(web.endsWith(sep) ? web : web + sep));
        return route.fulfill({
          body: await readFile(file),
          contentType: file.endsWith('.js')
            ? 'text/javascript'
            : file.endsWith('.css')
              ? 'text/css'
              : file.endsWith('.svg')
                ? 'image/svg+xml'
                : 'text/html',
        });
      }
      const payload = request.postDataBuffer();
      const answer = await app.inject({
        method: request.method(),
        url: path.slice(4) + url.search,
        headers: await request.allHeaders(),
        ...(payload ? { payload } : {}),
      });
      if (path.endsWith('/movies/603/playback') && answer.statusCode === 201)
        opened = answer.json().playback.mode === 'hls';
      if (path.endsWith('.ts') && answer.statusCode === 200) segment = true;
      await route.fulfill({
        status: answer.statusCode,
        body: answer.rawPayload,
        contentType: answer.headers['content-type'],
      });
    });
    await page.goto(origin);
    const click = (name) =>
      page.getByRole('button', { name, exact: true }).first().click({ timeout: 10000 });
    await click(profile);
    await click('Discover');
    await click('Fixture movie (2000)');
    const sheet = page.getByRole('dialog', { name: movie.title, exact: true });
    const play = sheet.getByRole('button', { name: 'Play', exact: true });
    await play.waitFor({ timeout: 15000 });
    const start = Date.now();
    await play.click();
    await writeFile(join(peer, 'resume'), '', { flag: 'wx' });
    await page.waitForFunction(activeFrenchFrame, undefined, { timeout: 20000 });
    const bytes = delivered();
    assert(opened && segment && bytes > 0 && bytes < total);
    await writeFile(
      join(peer, 'frame'),
      JSON.stringify({ firstFrameMs: Date.now() - start, bytes, total, activeFrenchCue: true }),
      { flag: 'wx' },
    );
    await page.waitForFunction(hasEnded, undefined, { timeout: 50000 });
    const closed = page.waitForResponse(
      (response) =>
        response.request().method() === 'DELETE' && response.url().includes('/playback/sessions/'),
    );
    await click('Close player');
    assert.equal((await closed).status(), 204);
    await page.locator('video').waitFor({ state: 'detached' });
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
