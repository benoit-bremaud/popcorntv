/* global process, console */
import assert from 'node:assert/strict';
import { statSync } from 'node:fs';
import { readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { createSyntheticFixture, decodeSyntheticMedia } from './progressive-playback-spike.mjs';
import { runPlayerSpike } from './player-spike.mjs';
import { validateBrowserEvidence } from './qbittorrent-spike.mjs';

assert.equal(process.env.PCTV_ARCHIVE_BROWSER_IT, '1');
const action = process.argv[2];
if (action === 'fixture') {
  await createSyntheticFixture(process.cwd(), 30, process.env.PCTV_ARCHIVE_SHEET_IT === '1');
} else {
  assert.equal(action, 'play');
  const front = resolve('front.mp4');
  const path = resolve('received/Archive (2026).mp4');
  const bytes = await readFile(front);
  const initialSize = statSync(path).size;
  const layout = JSON.parse(await readFile('layout.json', 'utf8'));
  assert.equal(layout.fileSize, bytes.length);
  const reference = await decodeSyntheticMedia({ inputPath: front });
  const result = await runPlayerSpike({
    source: {
      fixture: { front, bytes, durationSec: 30 },
      path,
      layout,
      subtitleSnapshot: (await readFile(path)).subarray(0, 65536),
      subtitleReference: reference.subtitles,
      prefix: () => statSync(path).size,
      async resume() {
        await writeFile('resume', '', { flag: 'wx' });
        for (let i = 0; i < 200; i++) {
          if (statSync(path).size > initialSize) return;
          await delay(50);
        }
        throw new Error('Transfer did not resume');
      },
      async firstFrame() {
        await writeFile('frame', '', { flag: 'wx' });
      },
    },
  });
  validateBrowserEvidence(result, bytes.length);
  assert(result.normalPlaybackEndObserved);
  console.log(
    JSON.stringify({
      first: result.firstBrowserFrame,
      caption: result.activeCueAtFirstFrame.activeFrenchCue,
      hls: result.hlsSessionStarted,
      ended: result.normalPlaybackEndObserved,
    }),
  );
}
