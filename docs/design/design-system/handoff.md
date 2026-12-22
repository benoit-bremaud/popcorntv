# Handoff

What #400 needs to build the components: measurements, behaviour, motion and the player contract.

- Values are tokens ([README § Source of truth](README.md#source-of-truth)); a number written
  here is the token's current value, given for reading, and the token wins on any difference.
- Components and states: [inventory](component-inventory.md). Strings:
  [UX writing](ux-writing.md). Accessibility rules: [review](accessibility-review.md).
- Screen layouts are specified with the mockups (#481).

## Viewports

| Name | Width | Token set | Input |
|---|---|---|---|
| Phone | 390 (from 320) | web | touch |
| Tablet | ≥ 768 (`breakpoint.md`) | web | touch, pointer |
| Desktop | ≥ 1024 (`breakpoint.lg`), drawn at 1440 (`breakpoint.xl`) | web | pointer, keyboard |
| TV | 1920 × 1080 (`breakpoint.tv`) | tv | D-pad, OK, Back |

- The TV set is chosen by the TV shell, not by width alone: a 1920 px desktop window keeps the
  web set.
- Page gutter `gutter.page`: 16 px web, 96 px TV; block margin `gutter.page-block`: 16 px web,
  54 px TV — the 5 % safe margin of 1920 × 1080.
- `poster.width` 144 px (phone), `poster.width-wide` 176 px (≥ 768 px), 240 px on TV; ratio 2:3.
  `row.gap` 12 px web, 32 px TV.

## Type

Space Grotesk (`font.family.display`) for display, titles and headings, Inter (`font.family.base`)
for the rest, both self-hosted; weights 400 (`font.weight.regular`), 600 (`font.weight.semibold`)
and 700 (`font.weight.bold`); sizes in `rem` (16 px root).

| Style | Web | TV | Family | Weight | Line height | Use |
|---|---:|---:|---|---|---:|---|
| `type.display` | 34 | 80 | display | bold | 1.1 | Hero title, pairing code; letter spacing −0.02 em |
| `type.title` | 24 | 52 | display | bold | 1.1 | Page and sheet title |
| `type.heading` | 20 | 38 | display | bold | 1.2 | Row and section heading |
| `type.body` | 16 | 28 | base | regular | 1.45 | Running text |
| `type.label` | 16 | 28 | base | semibold | 1.2 | Buttons, tabs, field labels |
| `type.meta` | 14 | 24 | base | regular | 1.2 | Year, duration, hints |

## Controls

| Property | Web | TV |
|---|---:|---:|
| `control.height` | 48 | 72 |
| `control.height-compact` | 36 | 56 |
| `target.min` | 44 | 72 |
| `icon.default` | 24 | 32 |
| `focus.ring-width` / `ring-offset` | 3 / 2 | 5 / 3 |

- `Button`: radius `button.radius` (pill), horizontal padding `space.5`, icon–label gap
  `space.2`; the compact height keeps a 44 px hit area. Colours per variant: `button.primary.*`,
  `button.secondary.*`, `button.danger.*` (fills) and `button.quiet.text` (no fill).
- `TextField`: height `control.height`, radius `radius.md`, 1 px `color.border.strong`, 2 px on
  focus plus the ring; label above, hint and error below in `type.meta`.
- `Chip`: `control.height-compact`, radius `chip.radius`.
- `Avatar`: fill `avatar.fill.<AVATAR_COLORS key>`, initial `color.text.on-avatar`.
- Glass: the top bar and the phone bottom tabs fill with `color.glass.fill` and a 1 px
  `color.glass.edge`; no live `backdrop-filter` unless measured on the TV (ADR-0052). The TV left
  rail is opaque `color.surface.default`. Menus,
  sheets and dialogs stay opaque (`color.surface.raised`). The edge is decorative: a control's
  boundary stays `color.border.strong`.
- Backdrop: the home hero lays a static radial gradient of `color.backdrop.aurora` behind the
  picture, under `color.veil`; never animated, never under text without the veil.
- `Dialog` / `Sheet`: radius `dialog.radius` / `sheet.radius` (24 px), `shadow.raised`,
  `color.surface.raised`, over `color.scrim`; dialog width 400–560 px, full width under 768 px.
- Layers: `z.sticky` header, `z.overlay` menus, `z.dialog` dialogs, sheets and the player,
  `z.toast` toasts above everything.

## Focus

- Ring: two `box-shadow` layers, the gap then the ring —
  `0 0 0 focus.ring-offset color.focus.gap, 0 0 0 calc(focus.ring-offset + focus.ring-width)
  color.focus.ring` — so the gap is painted on any background; it follows the component's radius.
  A transparent `outline` of the same width stays for forced-colours mode.
- A control filled with the primary cyan takes `color.focus.ring-on-action` (ink) instead of
  `color.focus.ring`, so the ring never merges with the fill (ADR-0052).
- Glow: a focused poster or button adds `shadow.glow` outside the ring; it never replaces it.
- `PosterCard`: scale `poster.focus-scale` (1.06) from the centre, `duration.focus` (240 ms),
  `ease.out`, above its neighbours (no layout shift: the row reserves the overflow).
- TV: exactly one focused element at any time; focus is restored per screen on Back; a row
  remembers its column.

## Motion

| Token | Value | Use |
|---|---:|---|
| `duration.press` | 120 ms | Press scale (`scale.press` 0.97) |
| `duration.ui` | 150 ms | Hover, colour, opacity |
| `duration.focus` | 240 ms | Focus grow, row scroll |
| `duration.overlay` | 300 ms | Dialog, sheet, player chrome |

- Easing `ease.out` for anything entering or answering an input.
- Reduced motion: see [review § Motion and time](accessibility-review.md#motion-and-time);
  implemented once, as a media query that sets `scale.focus` and `scale.press` to 1, every
  translation to 0, drops `shadow.glow` and keeps only opacity changes.

## Data states

- **Loading (X1)**: skeleton of the final layout after 150 ms (nothing before, to avoid a
  flash); `aria-busy` on the region, "Loading" in the live region.
- **Empty**: `EmptyState` with the string of
  [UX writing § Empty, error and offline](ux-writing.md#empty-error-and-offline-states).
- **Error (X2)**: the failed region only, with "Try again"; the rest of the page stays usable.
- **Offline (X3)**: full-page `EmptyState`; retry on the button and automatically when the
  browser reports the network back.
- **Roles (X8)**: an action the role cannot perform is absent, not disabled.

## Player

Decisions: [ADR-0051](../../architecture/decisions/0051-custom-player-controls-with-an-in-player-track-panel.md).
Server contract unchanged (ADR-0005, 0006, 0007, 0009, 0019).

### Layout

| Layer | Content | Web | TV |
|---|---|---|---|
| Top bar | Back, title, episode (`S2 · E4 · name`) | `type.heading`, `gutter.page` | same tokens |
| Transport, centred | −10 s, play / pause, +10 s | `player.transport-web` 72 px, `player.side-web` 48 px | `player.transport-tv` 96 px, `player.side-tv` 72 px |
| Scrubber | Track, buffered range, fill, thumb; elapsed left, remaining right (`type.meta`) | `player.scrubber-web` 6 px, `player.thumb-web` 16 px | `player.scrubber-tv` 10 px, `player.thumb-tv` 24 px |
| Chip row | Audio, Subtitles, Next episode; volume and full screen on the web only | `Chip` | `Chip` |

- Chrome sits on a `color.veil` gradient at the top and bottom; the centre of the picture stays
  clear.
- Phone portrait: the video keeps its ratio, centred; the chip row wraps under the scrubber.

### States

| State | Shown | Leaves on |
|---|---|---|
| Starting | Backdrop, `Spinner`, "Starting…" | First frame; error |
| Playing, chrome visible | All layers | 3 s without input → hidden; never hidden while a control has keyboard focus on the web or a panel is open |
| Playing, chrome hidden | Picture only, cursor hidden | Any input (the input only reveals; it does not act, except Space / K / OK) |
| Paused | All layers, kept | Play |
| Buffering | `Spinner` after 500 ms, chrome as it was | Data arrives |
| Track panel | Bottom `Sheet`, radio lists; playback continues | Choice, Escape / Back |
| Next-episode offer | Card bottom right: title, `Countdown` 10 s, "Next episode", "Stay here" | Choice; countdown end → next; Back → stay |
| Ended | "Start over", "Back"; next episode when there is one, never on a child account | Choice |
| Error | `EmptyState` over the last frame, "Resume where I was" (restarts a session at the saved position), "Back" | Choice |
| Taken over | Message `player.takenOver`, "Back" | Back |

- The offer appears at 90 % of the duration (the `finished` threshold of ADR-0017). When the
  profile switched the countdown off, the card stays without it. A child account gets no offer:
  the episode ends on the Ended screen, without next episode (J4, flow F13).
- An audio change restarts the session with `audioIndex` at the current position (ADR-0019) and
  shows Buffering; a subtitle change swaps the `<track>` without interruption.
- Progress is saved as today (every 10 s, on pause, on close; ADR-0007); a trailer saves none
  and has no chip row.

### Keys

| Action | Web keyboard | TV remote |
|---|---|---|
| Play / pause | Space, K | OK on the scrubber or on Play / pause |
| Seek ±10 s | ← / → | ← / → on the scrubber (the initial stop); OK on −10 s / +10 s |
| Volume | ↑ / ↓, M mutes | TV's own volume keys |
| Chip row | Tab | ↓ from the scrubber |
| Subtitles on / off (last chosen track, else the first) | C | the Subtitles chip opens the panel |
| Full screen | F, double click | n/a (always full screen) |
| Close the top layer | Escape | Back |

- Back closes in order: track panel, next-episode offer, then the player (history entry per
  ADR-0024).
- TV focus stops and moves: [TV focus map § 4](../wireframes/2026-12-18-tv-focus-map.md#4-player-s10).
- Holding ← / → repeats the seek; the scrubber announces `player.position` at the end of a seek,
  not on every step.

### Accessibility

- Scrubber: `role="slider"`, `aria-valuemin` 0, `aria-valuemax` duration in seconds,
  `aria-valuetext` `player.position`; Home / End go to the start / the end minus 10 s.
- Play / pause is one button whose name changes; mute and full screen expose `aria-pressed`;
  <kbd>C</kbd> announces "Subtitles on" / "Subtitles off" in the live region.
- State changes ("Playing", "Paused", "Loading") go to the live region; the countdown announces
  once at its start, not every second.

## What the build must not do

- Hard-code a colour, a size, a radius or a duration: every value comes from the generated
  `tokens.css`.
- Add a component or a state that is not in the inventory without updating the inventory in the
  same pull request.
