# UC5 (HLS branch) — Watch a title the browser cannot read natively

> **Feature**: Playback — [use cases](../diagrams/playback/01-use-case.md),
> [sequence](../diagrams/playback/02-sequence-watch-a-title.md),
> [jump](../diagrams/playback/02-sequence-jump-in-a-title.md),
> [state](../diagrams/playback/05-state-playback-session.md)
> **Issue**: #8 · **Related ADRs**: ADR-0001, ADR-0004, ADR-0005, ADR-0006,
> ADR-0055 (#645: R7, R8, §2.4 and extension 5d)
> Format: Cockburn casual use case.

## 1. Requirements

- **R1** Every scanned film or episode with a video stream gets a **Play** button; the
  note *Not playable in this browser yet* disappears.
- **R2** Pressing Play asks the server for a playback session; the server is the single
  authority on direct vs HLS. It reuses `directPlayMime` (packages/shared) to confirm the
  browser's direct-play answer; anything else is served as HLS.
- **R3** HLS: the server runs one FFmpeg process per session, writing a playlist and
  segments into a private temp directory; only those files are served, by session id.
- **R4** A session is killed (FFmpeg stopped, directory removed) on `DELETE`, after 60 s
  without any request from its player, and on server shutdown.
- **R5** At most `TRANSCODE_MAX_SESSIONS` (default 1) HLS sessions run at once
  (requirements: "transcoding runs one stream at a time").
- **R5b** At the limit, a Play takes over a slot instead of failing (ADR-0012): first the
  caller's own oldest session, else, for an owner, the oldest viewer session. A viewer
  never takes another account's slot, an owner never takes another owner's. The session
  taken over is closed as on `DELETE`: its next request answers `404 session_not_found`
  and its player shows the 4a message; a pending open taken over answers 3d.
- **R6** Done when an MKV/HEVC + AC-3 (or similar) file plays through HLS in Chromium and
  Firefox.
- **R7** The bar shows the time and the length of the film, from the first picture, also after a
  resume. It falls back to the converted part only when the length is unknown.
- **R8** The viewer can jump anywhere in a library film, before the resume point included. Two
  exceptions stay inside the converted part: a film played while it arrives, and a browser that
  only plays HLS natively (ADR-0055).

## 2. Data rules

### 2.1 Direct vs HLS (server)

`POST /playback/sessions` body `{ mediaId: uuid, directPlay: boolean }`, where
`directPlay` is the browser's `decidePlayback(...).mode === 'direct'` (only the browser
can run `canPlayType`).

- `directPlay && directPlayMime(media) !== null` → `200 { mode: 'direct', url:
  '/media/:id/file', mime }`. No session, no state.
- otherwise → HLS session → `201 { mode: 'hls', sessionId, url:
  '/playback/sessions/:id/index.m3u8' }`.

### 2.2 Remux vs transcode, per stream (ADR-0006 §1)

First video stream; the audio stream chosen by `audioIndex` (spec audio-track R3), the
first by default.

| Stream | Copied when codec is | Otherwise |
| ------ | -------------------- | --------- |
| video  | `h264`               | `libx264 -preset veryfast -crf 23 -pix_fmt yuv420p`, scaled down to ≤ 1080 lines, keyframe every 6 s |
| audio  | `aac`, `mp3`         | `aac -b:a 160k -ac 2` |

A file without audio maps video only. Subtitles are ignored (#24).

### 2.3 FFmpeg output (ADR-0006 §2)

MPEG-TS segments, 6 s target, `EVENT` playlist growing as FFmpeg writes it
(`#EXT-X-ENDLIST` added at the end): `<dir>/index.m3u8`, `<dir>/segment-00000.ts` …
The media path is the argument of `-i`; the process is spawned without a shell.

### 2.4 Film time in the playlist (ADR-0055)

**Server.** The file FFmpeg writes is not changed. When `offsetSec > 0`, the playlist route adds,
before the first segment:

- `#EXT-X-GAP` segments of 6 s, the last one shorter, whose durations add up to `offsetSec`, with
  the fixed address `gap.ts`, never served (404);
- then one `#EXT-X-DISCONTINUITY`;
- `#EXT-X-TARGETDURATION` is raised to 6 when FFmpeg wrote less;
- `#EXT-X-VERSION` is raised to 8, the version that defines the gap tag.

The gap depends on `offsetSec` only, never on the target duration: FFmpeg raises that one while it
writes a copied film, and a gap that changes between two answers stops playback with a fatal error.
A pure function builds the text.

**Web.**

| Value | Rule |
| ----- | ---- |
| Length of the bar | `durationSec` of the title, or of the start answer for a film that arrives, given to hls.js at attachment; unknown → not given |
| First position | `startSec`. hls.js receives it as its start position and goes there itself; in direct play and native HLS the element is moved at `loadedmetadata`. When the first picture comes a fraction of a second later (copied sound, converted video), the player goes to that picture, 0.01 s after its start because Chromium truncates the position it is given. Later moves into that empty start (1 s at most) do the same; any other place of the converted part stays reachable, also when a start on a keyframe loads the second segment first |
| Position known | once the picture at the first position is ready; false during any move, and from a jump until the picture of the new session. Nothing is saved while it is false: timer, pause, close, next episode |
| Position saved | the element's own time, floored: `offsetSec` is no longer added |
| Subtitles | requested with `offsetSec=0` |
| Converted part | from `offsetSec` to the end of the last playlist segment, each edge within 0.5 s: playlist times and real pictures differ by a fraction |

**Jump** to `t` outside the converted part of a library film (extensions 5d to 5g):

- `startSec` is `floor(t)`, at most `durationSec − 1`, because the server starts over at or past the
  end.
- The same `<video>` stays in place with the message over it: full screen, volume and the chosen
  subtitles are kept.
- The player notes whether the film was playing, pauses it, and stops the loading of the old hls.js.
  That instance is destroyed only when the new one attaches, so the bar stays usable. The film
  plays again only if it was playing.
- Chromium pauses the film during a drag of the bar and sends `play` at its end: a `play` received
  while the jump is prepared means *play once ready*.
- hls.js can move the position by itself to skip a hole. It reports `bufferSeekOverHole` first: the
  move that follows, while a jump is pending, is not the viewer's and is ignored.
- From the first move until the new session attaches, every move of the viewer sets the new target,
  even inside the old converted part.
- Each start has a number. Only the latest may change the screen, save or fail; an older one is
  closed as soon as its session is known.
- The slot of the closed session may still be held (`202`). A `busy` answer is therefore tried again
  every second, for 10 s at most, before message 3c.

## 3. UC5 — Watch a title (HLS)

**Primary actor**: Viewer. **Precondition**: the title was scanned (UC1), its detail
dialog is open (UC4).

Main scenario:

1. The viewer presses **Play**.
2. The web computes `decidePlayback` and posts `{ mediaId, directPlay }`.
3. The server finds the media, decides HLS (2.1), creates a temp directory, spawns
   FFmpeg (2.2, 2.3), waits until `index.m3u8` exists and answers `201`.
4. The web opens the player and attaches hls.js (or the native HLS support of Safari) to
   the playlist URL; playback starts.
5. While the player is open, the web sends `POST /playback/sessions/:id/heartbeat`
   every 20 s; hls.js fetches the playlist and segments.
6. The viewer closes the player; the web sends `DELETE /playback/sessions/:id`; the
   server kills FFmpeg and removes the directory. Focus returns to Play.

Extensions:

- 2a. `directPlay` confirmed (2.1) → `200 mode: direct`; the #7 flow runs unchanged.
- 3a. Unknown media, row without file, or stored path no longer confined → `404
  media_not_found` (same path guard as #7).
- 3b. Media without a video stream → `422 not_playable`; no Play button is shown for it.
- 3c. `TRANSCODE_MAX_SESSIONS` reached and no slot may be taken over (R5b) →
  `503 transcode_busy`; the player shows *Another
  title is being transcoded. Try again later.*
- 3d. FFmpeg exits or cannot spawn, or no playlist after 20 s → session removed,
  `502 transcode_failed`;
  the player shows *This file could not be played*.
- 4a. hls.js reports a fatal error (or its chunk cannot load) → same message as 3d, the
  session is deleted at once.
- 5a. No request for 60 s (tab closed, network lost) → the watchdog kills the session.
- 5b. Request on a closed or unknown session → `404 session_not_found`.
- 5c. Segment name not matching `segment-NNNNN.ts` → `404` (no path is built from it).
- 5d. The viewer jumps to `t` outside the converted part of a library film → the player stops
  loading, waits 300 ms without another move, closes the session, opens one at `t` with the same
  audio track, and shows *Preparing playback…* meanwhile. It then plays, or stays paused, as
  before the jump. No position is saved in between.
- 5e. Another jump, a close or *Next episode* while that session starts → the session is closed as
  soon as it is known; only the last request counts. The next start waits for that answer, up to the
  probe and start limits of the server.
- 5f. That session is refused or fails → messages of 3c and 3d; the position saved before the jump
  is kept, also when the player is then closed.
- 5g. FFmpeg has written the last segment → a jump after it stays in the session, which ends there.
- 5h. A film played while it arrives, jump past the converted part → the player goes back to the last
  position shown before the jump (never recorded while a jump is in progress) and says *This part
  has not arrived yet.* until the viewer's next move or for 5 s. That return is not a move of the
  viewer and is never refused. After an interruption, the interruption message stays instead.
- 5i. A film played while it arrives, with `playbackMayPause` → *Playback may pause while more video
  arrives.* shows at the start, until 5 s of playback without a wait or a pause, and at the latest
  when the playlist is closed. Then only a real wait shows a message, *Waiting for more video…* (#649).

## 4. Non-functional

- `transcoder.ts` is the child-process egress to FFmpeg and `keyframe-probe.ts` a one-packet
  FFmpeg run (a copied resume's real start, ADR-0023); tests inject fakes. No real FFmpeg or
  ffprobe in unit tests; `FFMPEG_IT=1 pnpm test` adds the opt-in real-FFmpeg check of
  the keyframe probe.
- Temp root `TRANSCODE_DIR` (default `data/transcode`); at start only the `session-*`
  directories a previous run left are removed; one `mkdtemp` directory per session;
  segment names validated before any `join`.
- At most `TRANSCODE_MAX_SESSIONS` sessions, counted before the first `await`, so
  concurrent requests cannot exceed it; a take-over (R5b) forgets the old session before
  that count too. A ready session whose FFmpeg crashes is closed.
- Playlist served as `application/vnd.apple.mpegurl`, segments as `video/mp2t`, both
  `Cache-Control: no-store`.
- hls.js is loaded with a dynamic `import()` only for HLS sessions: the catalog bundle
  does not grow.
- ADR-0004 tokens and motion; the player opens exactly as in #7.

## Log events

See the event catalog of the [logging spec](logging.md#3-event-catalog) (ADR-0021).
