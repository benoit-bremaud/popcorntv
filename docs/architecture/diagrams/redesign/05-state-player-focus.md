# State diagram — focus in the TV player

Where the remote's focus sits in the player (S10) and what each key does, for the TV app and the
web TV breakpoint.

> **Feature**: redesign, screen S10 ([TV focus map § 4](../../../design/wireframes/2026-12-18-tv-focus-map.md#4-player-s10))
> **Related ADRs**: ADR-0024, ADR-0051

## Diagram

```mermaid
stateDiagram-v2
  [*] --> Hidden: first frame
  state "Chrome hidden" as Hidden
  state "Chrome visible" as Visible {
    [*] --> Scrubber
    Scrubber --> Transport: ↑ / focus on Play-pause
    Transport --> Scrubber: ↓
    Scrubber --> Chips: ↓ / focus on the remembered chip
    Chips --> Scrubber: ↑
    Scrubber --> Scrubber: ← / → seek ±10 s, OK play / pause
    Transport --> Transport: ← / → move, OK acts
    Chips --> Chips: ← / → move
  }
  state "Track panel" as Panel
  state "Next-episode offer" as Offer
  Hidden --> Visible: any key except OK and Back / focus restored
  Hidden --> Hidden: OK / play / pause
  Visible --> Hidden: 3 s without input [playing, no panel]
  Chips --> Panel: OK on Audio or Subtitles
  Panel --> Chips: Back, or a choice / focus on the chip
  Visible --> Offer: 90 % of the duration [an episode follows, not a child account]
  Hidden --> Offer: 90 % of the duration [an episode follows, not a child account]
  Offer --> Visible: Back or Stay here / focus restored
  Offer --> [*]: Next episode or countdown end / next episode
  Visible --> Ended: end of the media
  Hidden --> Ended: end of the media
  Ended --> [*]: Back, Start over or Next episode
  Visible --> [*]: Back
  Hidden --> [*]: Back
```

## Notes

- `Scrubber` is the initial stop of `Chrome visible` (focus map, decision 3).
- Error and Taken over replace the chrome with their own actions (focus map § 4) and leave on
  Back; Buffering keeps the focus where it is. They are left out to keep the diagram readable.
- Back closes the top layer first (track panel, then offer, then the player), as in
  [07-state-history-layer](../catalog/07-state-history-layer.md).
