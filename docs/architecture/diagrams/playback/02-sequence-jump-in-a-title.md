# Sequence diagram — playback — jump in a converted title

What happens when the viewer moves the bar of a film played through HLS.

> **Feature**: UC5 Watch a title, UC6 Resume a title — [use cases](01-use-case.md),
> [spec](../../specs/hls-transcode.md#24-film-time-in-the-playlist-adr-0055)
> **Related ADRs**: ADR-0006, ADR-0012, ADR-0055

## Context

The session was opened as in [watch a title](02-sequence-watch-a-title.md) or
[resume a title](02-sequence-resume-a-title.md). The bar shows the time of the film.
*Converted part*: from `offsetSec` to the end of the last segment in the playlist.

## Diagram

```mermaid
sequenceDiagram
  actor V as Viewer
  participant P as Web player
  participant API as Session routes
  participant SM as SessionManager
  participant FF as FFmpeg

  V->>P: move the bar to t
  alt no jump pending, and t inside the converted part or after it once FFmpeg has written the last segment
    P->>P: play from t (same session)
  else film played while it arrives, t past the converted part
    P->>P: back to the last position played
    P-->>V: "This part has not arrived yet."
  else library film, t outside the converted part or a jump already pending
    P->>P: note playing or paused, pause, stop loading, wait 300 ms without another move
    P-->>V: "Preparing playback…"
    P->>API: DELETE /playback/sessions/:id
    API->>SM: close(id)
    SM->>FF: kill
    API-->>P: 204, or 202 when the drain is not confirmed
    P->>API: POST /playback/sessions {mediaId, directPlay: false, startSec: floor(t), audioIndex}
    API->>SM: open(…, startSec, audioIndex)
    opt slot still held after a 202
      API-->>P: 503 transcode_busy
      P->>API: same POST every second, 10 s at most
    end
    SM->>FF: -ss startSec -i path
    alt session ready
      API-->>P: 201 {sessionId, url, startSec, offsetSec}
      alt closed, next episode or moved again while it was starting
        P->>API: DELETE /playback/sessions/:id (the one just opened)
        P->>P: moved: start again at the last position asked. Otherwise: stop
      else
        P->>API: GET index.m3u8
        API-->>P: gap segments up to offsetSec, then the converted ones
        P-->>V: picture at t, playing or paused as before
      end
    else busy or failed
      API-->>P: 503 transcode_busy or 502 transcode_failed
      P-->>V: message of extension 3c or 3d
    end
  end
```

## Notes

- The old session is closed first: opening first could take over the session of the same viewer on
  another device (spec R5b). That stays possible in one rare case, when the old session answered
  `202` and every slot is taken.
- The `<video>` and the old hls.js stay in place until the new session attaches.
- No position is saved between the jump and the first picture at `t`.
- Direct play is not concerned: the browser jumps in the file itself.
