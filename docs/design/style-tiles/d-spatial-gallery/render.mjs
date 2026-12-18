/* global window, console -- runs under Node; the window callbacks run in the page */
// Renders the five boards of direction D to ../d-spatial-gallery-<board>.png with headless Chromium.
// Run from the repository root: node docs/design/style-tiles/d-spatial-gallery/render.mjs
// Playwright resolves from apps/web; the page needs network access (three.js, fonts, icons).
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(path.resolve(here, '../../../../apps/web/package.json'));
const { chromium } = require('@playwright/test');

const BOARDS = {
  tile: { width: 1440, height: 1960 },
  'home-tv': { width: 1920, height: 1080 },
  'player-tv': { width: 1920, height: 1080 },
  'profiles-tv': { width: 1920, height: 1080 },
  'home-phone': { width: 390, height: 844 },
};

const browser = await chromium.launch({
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
});
const page = await browser.newPage();
const page_url = pathToFileURL(path.join(here, 'index.html'));
for (const [board, viewport] of Object.entries(BOARDS)) {
  await page.setViewportSize(viewport);
  page_url.search = `?board=${board}&webgl`;
  await page.goto(page_url.href);
  await page.waitForFunction(() => window.__ready === true, null, { timeout: 120_000 });
  const error = await page.evaluate(() => window.__error);
  if (error) throw new Error(`${board}: ${error}`);
  await page.waitForTimeout(500);
  const file = path.join(here, '..', `d-spatial-gallery-${board}.png`);
  await page.locator('.board').screenshot({ path: file });
  console.log(board, JSON.stringify(await page.evaluate(() => window.__stats)));
}
await browser.close();
