# UC25 — Choose the audio track

The viewer picks the audio track (language) of a file with several before pressing Play.

> **Feature**: Watch — [use cases](../diagrams/playback/01-use-case.md)
> **Issue**: #136 · **Related ADRs**: ADR-0005, ADR-0006, ADR-0019
> Format: Cockburn casual use case.

## 1. Requirements

- **R1** `audioTracks(streams)` (packages/shared, pure) lists a file's audio streams,
  numbered among them, with codec and language.
- **R2** `POST /playback/sessions` accepts `audioIndex` (integer 0–99, default 0). Any value
  but 0 is served through HLS even when the browser could play the file directly: browsers
  cannot switch the track of a direct `<video>` (ADR-0019). An index past the last track
  is the first track (R3) and may still play directly.
- **R3** FFmpeg maps `0:a:<audioIndex>` and encodes that track by its own codec (copied when
  HLS-safe, else stereo AAC); an index past the last track falls back to the first.
- **R4** The detail dialog shows an **Audio** select (readable language name, with the
  code as fallback and "Track N" when missing or undetermined, plus the
  codec) when the title (a series: its first episode) has more than one track and
  the title, or one of its episodes, can play. Until the viewer
  picks a track, every file plays its first one (direct play kept). A pick applies to every
  Play of the dialog, Next episode included, matched on each file: the same index when it
  has the chosen language, else the first track of that language, else the same index, else the
  first. Two tracks with the same label also carry their number.
- **R5** Done when `audioTracks`, the FFmpeg mapping, the forced HLS and the select have
  tests.
