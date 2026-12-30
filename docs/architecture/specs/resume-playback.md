# UC6 — Resume a title · UC7 — Play the next episode

> **Feature**: Playback — [use cases](../diagrams/playback/01-use-case.md),
> [sequence](../diagrams/playback/02-sequence-resume-a-title.md),
> [class](../diagrams/playback/04-class.md)
> **Issue**: #9 · **Related ADRs**: ADR-0004, ADR-0005, ADR-0006, ADR-0007
> Format: Cockburn casual use case.

## 1. Requirements

- **R1** While a title plays, the web saves its position every 10 s, on pause and when
  the player closes. Positions are stored per profile and media (`WatchProgress`).
- **R2** Positions belong to the active profile (#10, ADR-0008); the rows saved before
  profiles existed belong to the seeded profile `default` (ADR-0007 §1).
- **R3** A title with a saved, unfinished position offers **Resume from mm:ss** next to
  **Start over** in its detail dialog. An episode's ▶ resumes at its saved position.
- **R4** A title is *finished* when its position is ≥ 90 % of its duration
  (`isFinished`) or it is marked watched (`watched_at`, spec watched-marks R1). A finished title starts over and offers no resume.
- **R5** Resume works for direct play and HLS through the same `POST /playback/sessions`.
  In HLS, FFmpeg starts at the offset (ADR-0007 §2); a later jump outside the converted part
  opens a new session (ADR-0055).
- **R6** When an episode is finished or ends, the player offers **Next episode** (the
  next one by season, then episode number). Pressing it plays that episode in the same
  player (ADR-0007 §4).
- **R7** Done when a reload resumes at the saved position (direct and HLS), the next
  episode is offered, and `isFinished` / the progress repository have unit tests.

## 2. Data rules

### 2.1 Storage

Table `watch_progress`: `profile_id` (FK `profiles.id`, cascade delete), `media_id` (FK
`media.id`, cascade delete), `position_sec` (integer ≥ 0), `updated_at` (ISO text).
Primary key `(profile_id, media_id)`: one row per profile and title, upserted.

### 2.2 API

- `PUT /profiles/:profileId/media/:id/progress` body `{ positionSec: integer ≥ 0 }` → `204`. The position is
  clamped to the media duration when it is known. `400` on a bad body, `404
  media_not_found` for an unknown media or a `series` row, `404 profile_not_found`
  for an unknown profile.
- `GET /profiles/:profileId/progress` → `200 WatchProgress[]`, every row of that profile:
  `{ mediaId, positionSec, durationSec, finished, updatedAt }`, newest first.
- `POST /playback/sessions` body gains `startSec?: integer ≥ 0` (default 0). Both
  answers gain `startSec`, the effective resume point (0 when the asked one is at or past
  the end, 4b), and `offsetSec`, the media time at which the converted part starts:
  - direct → `offsetSec: 0`; the web seeks the `<video>` to `startSec` itself;
  - HLS → FFmpeg gets `-ss` before `-i`. Re-encoded video: `-ss startSec`,
    `offsetSec: startSec`. Copied H.264: FFmpeg starts on a keyframe before `startSec`;
    the server first runs FFmpeg's own seek on one packet to learn where, and answers that
    as `offsetSec` (ADR-0023). A failed probe falls back to `startSec` with a warn log.

  The web reports `video.currentTime` as the position: it is the film's time in every mode
  (ADR-0055).

### 2.3 Finished

`isFinished({ positionSec, durationSec })` (packages/shared, pure) = `durationSec` known
and `> 0` and `positionSec ≥ 0.9 × durationSec`. Unknown duration → never finished by
position. The `finished` flag of `GET /progress` is also true when the title is marked
watched (`watched_at`, spec watched-marks R1), duration or not.

### 2.4 Resume offer

Offered when a row exists, is not finished and `positionSec ≥ 10` (a few seconds of
play are not worth a prompt). The label formats the position as `h:mm:ss` or `m:ss`.

## 3. UC6 — Resume a title

**Primary actor**: Viewer. **Precondition**: the title was watched before (UC5) and its
detail dialog is open (UC4).

Main scenario:

1. The detail dialog loads `GET /profiles/:profileId/progress` (Play appears once it answered) and shows **Resume from 12:34** and **Start
   over**.
2. The viewer presses **Resume**.
3. The web posts `{ mediaId, directPlay, startSec: 754 }`.
4. The server answers direct (`offsetSec: 0`) or opens an HLS session whose FFmpeg
   seeks to 754 s; re-encoded it starts there (`offsetSec: 754`), copied it starts on the
   keyframe before, which the probe reports (e.g. `offsetSec: 750.5`, ADR-0023).
5. The player starts at `startSec` of the film's time, whatever the mode (ADR-0055).
6. Every 10 s while playing, on pause and on close, the web sends `PUT
   /profiles/:profileId/media/:id/progress` with `currentTime`, which is the film's time.
7. The viewer closes the player; the last position is saved (`keepalive`) and, once that
   save settled, the detail dialog reloads the progress.

Extensions:

- 2a. **Start over** (or replaying a finished title) → `startSec: 0`; the old position,
  `finished` included, is overwritten by the next save, unless the title is marked watched
  (`watched_at`, spec watched-marks): it stays finished until unmarked.
- 4a. HLS input seeking lands on the keyframe before the offset when the video is copied:
  the picture starts up to one keyframe interval early, and `offsetSec` reports that
  keyframe (ADR-0023, #55), so the timeline, saved positions and subtitle cues stay
  exact. The playlist declares the part before that keyframe as a gap
  (ADR-0055). Only a failed probe reports `startSec` (the pre-#55 drift, logged).
- 4b. `startSec` at or past the known duration → the server starts over (`offsetSec: 0`),
  so FFmpeg never holds a slot for an empty output. Both `startSec` and `positionSec` are
  capped at one week of media time (400 beyond).
- 5a. Nothing is saved before the picture at the resume point is ready, so an early close or
  pause cannot overwrite the saved position with 0.
- 6a. A save fails (network) → ignored; the next one carries the newer position.
- 6c. Saves are queued one after another, so an older position can never land last.
- 6b. The title is deleted by a re-scan → its rows go with it (cascade).

## 4. UC7 — Play the next episode

**Precondition**: an episode plays and a later episode of the same series exists.

1. The position crosses 90 % of the file's duration (of the element's in direct play when
   the file's is unknown; never of a growing HLS playlist) or the video ends.
2. The player shows **Next episode: <title>**, under the close button, clear of the native controls
   (#648).
3. The viewer presses it; the player saves the current position and plays the next
   episode from its own resume point (or 0).

Extensions:

- 1a. Last episode of the series → nothing is offered.
- 2a. The video is in full screen: only the video is displayed, so the button is hidden. When the
  episode ends, the player leaves full screen and the button shows. Before the end, the viewer
  leaves full screen to reach it (#648).
- 3a. The viewer ignores it → nothing happens; no autoplay countdown in the MVP.

## 5. Non-functional

- `watch_progress` lives in SQLite only; the history never leaves the server
  (data-flow 06).
- Saves are idempotent upserts; at most one every 10 s per open player, plus pause/close.
- `ffmpegArgs` stays pure; `-ss` is placed before `-i` (input seeking) and only when
  `startSec > 0`.
- ADR-0004 tokens and motion; no inline style; the Resume / Start over / Next episode
  buttons reuse `.button` and `.chip`.
