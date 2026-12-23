# Component inventory

Every component of the redesign, where it is used, its variants and its states, sorted by Atomic
Design level; each one maps 1:1 to a React component in #400.

- Screens (S01–S19, R1–R3) and cross-cutting states (X1–X8):
  [screen inventory](../../architecture/specs/redesign-screen-inventory.md).
- Tokens and their source of truth: [README § Source of truth](README.md#source-of-truth).
- Measurements and behaviour: [handoff](handoff.md).

## Reading the states

Interaction states, in this order: rest, hover, focus-visible, pressed, selected, disabled,
read-only, loading, error, success, dragged. Data states: loading, empty, nominal, overflowing,
partial, error, stale, offline, unknown, out of range.

Shared rules, not repeated in the tables:

- **Hover** exists on the web only; the TV and the phone remote have none.
- **Focus-visible** is the cyan ring (ink on a cyan control) of [handoff § Focus](handoff.md#focus) on every focusable
  component, never colour alone.
- **Dragged**: n/a everywhere except the scrubber thumb — nothing else is moved by drag.
- **Read-only**: n/a everywhere except the text field — a value that cannot change is drawn as
  text, not as a locked control.
- A state marked "n/a" carries its reason.

## Atoms

| Component | Where used | Variants | States | Notes |
|---|---|---|---|---|
| `Button` | Every screen | primary, secondary, quiet, danger; sizes default and compact; with leading icon | rest, hover, focus-visible, pressed, disabled, loading (spinner replaces the icon, label kept, `aria-busy`); selected n/a (a toggle is a `Chip`); error and success n/a (reported by `Toast` or `InlineMessage`) | Pill; one primary per view; label is a verb |
| `IconButton` | Header, player, dialogs, rows | default, on-media (over video, with `color.veil` disc); sizes default and compact | rest, hover, focus-visible, pressed, disabled; selected for toggles (mute, full screen) with `aria-pressed`; loading n/a (the action is instant) | Always an accessible name; target `target.min` even when the glyph is smaller |
| `Link` | Auth screens, sheets, 404 | inline, standalone, external (new tab, trailing icon) | rest, hover, focus-visible, pressed; visited n/a (app navigation, not a document); disabled n/a (a link that cannot be followed is removed) | Underlined in running text |
| `TextField` | S01–S03, S05, S08, S16, R1 | text, password (show / hide), search (clear button), code (S17 / R1, grouped digits) | rest, hover, focus-visible, disabled, read-only, error (message below, `aria-describedby`), success n/a (the next step is the confirmation); loading n/a (the submit button carries it) | Label always visible; placeholder never the label |
| `Select` | S09 (copy), S16 | default | rest, hover, focus-visible, pressed (open), disabled, error; loading n/a (options are known before render) | Native `<select>` on the web; radio list in a `Sheet` on the TV |
| `Checkbox` / `Switch` | S16, profile settings, my providers | checkbox, switch | rest, hover, focus-visible, pressed, selected, disabled; error n/a (a failed save restores the value and raises a `Toast`) | Switch only for a setting applied at once |
| `Radio` | Track panel, sort, TV select | default | rest, hover, focus-visible, pressed, selected, disabled; loading and error n/a (a choice is local, nothing to wait for) | One group = one arrow-key stop on the web |
| `Chip` | Genre filters (S07), player chip row, my providers | filter (toggle), action (opens a panel), with leading icon | rest, hover, focus-visible, pressed, selected (`color.selected.default`, check icon), disabled; loading and error n/a (a filter is applied locally; an action chip opens its panel, which owns those states) | Selected is never colour alone: the check icon is added |
| `Badge` | Poster, profile tile, title sheet | watched (check), kids, new, count (bell), resolution / audio format (neutral) | nominal; overflowing: count caps at "9+"; unknown: neutral badge hidden rather than "?" | Not focusable; has a text alternative |
| `Avatar` | S04, S05, header, S15 | sizes header, tile; eight colours; initial or icon | nominal, unknown (no name → person icon) | Colour is decorative; the name is always next to it or in the accessible name |
| `Icon` | Everywhere | Iconoir, 1.5 px stroke, sizes sm / md / lg | n/a — not interactive; its control carries the states | Decorative icons are `aria-hidden`; meaningful ones sit in a named control |
| `ProgressBar` | Poster, episode row, admin scan | determinate, indeterminate | nominal, loading (indeterminate), out of range (clamped to 0–100 %) | `role="progressbar"` with a text value; 3:1 fill on track |
| `Spinner` | Button, player buffering | sizes sm / lg | loading only | Paired with a `LiveStatus` text; replaced by a static icon under reduced motion |
| `Skeleton` | X1 on every data view | text line, poster, tile, row | loading only | Final layout, no shimmer under reduced motion |
| `Scrim` | Dialog, sheet, player chrome | modal (`color.scrim`), media gradient (`color.veil`) | n/a — not focusable; shown with its layer | Not focusable; click closes the layer on the web |
| `Tooltip` | Icon buttons on the web | default | shown on hover and focus, hidden on Escape | n/a on TV and phone: the label is drawn |
| `Kbd` | Player help, 404 | default | n/a — static text | Web only |

## Molecules

| Component | Where used | Variants | States | Notes |
|---|---|---|---|---|
| `PosterCard` | S06–S08, S12, R2 | library, discover; widths `poster.width` / `-wide`; with progress, watched badge, wished mark | rest, hover (overlay `color.hover-overlay`), focus-visible (ring + scale `poster.focus-scale`, ring only under reduced motion), pressed (scale `scale.press`), disabled n/a (an unavailable title is not listed); data: loading (skeleton), nominal, partial (no poster → title on `color.surface.raised`), overflowing (title on two lines, then ellipsis, full title in the accessible name), stale n/a (refreshed with the row) | The whole card is one link |
| `ProfileTile` | S04, S05 | pick, manage (edit overlay), add | rest, hover, focus-visible, pressed, selected (current profile, ring `color.selected.default` + label), disabled (last profile cannot be deleted: the delete action is, not the tile) | Kids badge when the account is a child one |
| `EpisodeRow` | S09 | default, current, with progress | rest, hover, focus-visible, pressed, selected (playing now); data: nominal, partial (no still, no synopsis), overflowing (synopsis clamps to three lines), unknown (no number → file name) | One row = one Play target; watched toggle is a second stop |
| `FormField` | Every form | field + label + hint + error | as `TextField`; error links the message | Required marked in text, not by an asterisk alone |
| `InlineMessage` | Forms, sheets, admin | info, success, warning, danger | nominal | Icon + text + status colour; `role="alert"` for danger only |
| `Toast` | After an action | success, danger, with undo | shown, dismissed (5 s, kept while focused or hovered) | Announced through `LiveStatus`; never the only place of an error the user must act on |
| `EmptyState` | X2, S06–S08, S12, S14, S16 | empty, error, offline (X3) | nominal | Heading, plain cause, one action ([UX writing](ux-writing.md#empty-error-and-offline-states)) |
| `SearchBox` | Header, S08, S12, R2 | header (collapsed on phone), page | rest, focus-visible, loading (spinner in the field), nominal, empty query | Clear button appears with text |
| `Menu` | S15, row overflow, copy select | default | closed, open; items: rest, hover, focus-visible, pressed, disabled, selected (check) | Roving focus; Escape closes and returns focus |
| `Tabs` | Header (Library / Discover), S16 | primary navigation, section | rest, hover, focus-visible, pressed, selected (underline + weight, `aria-current` or `aria-selected`), disabled n/a (a tab the role cannot open is absent, X8) | Arrow keys move, each tab is a URL (ADR-0041) |
| `ProviderOffer` | S09, S13 | flatrate, rent, buy, free | rest, hover, focus-visible, pressed, selected (my provider); data: empty (section hidden), partial (no logo → name) | Opens the TMDB watch page in a new tab (ADR-0029) |
| `TrackList` | Track panel, S09 | audio, subtitles | as `Radio`; data: empty (subtitles: "Off" only; audio: one track, list read-only as text), unknown (language unknown → "Track 2") | — |
| `Countdown` | Next-episode offer | ring + number | running, cancelled; never shown on a child account (no offer) | Ring decorative; number only under reduced motion |
| `CodeDisplay` | S17, S18 | code, code + QR | nominal, expired (dimmed + "New code"), loading | Digits grouped by three, `type.display` on TV |

## Organisms

| Component | Where used | Variants | States | Notes |
|---|---|---|---|---|
| `AppHeader` | S06–S09, S12, S16 | web (top bar), phone (top bar + bottom tabs), TV (left rail, D4) | nominal, scrolled (top bar and bottom tabs `color.glass.fill` with a 1 px `color.glass.edge` at rest and scrolled; TV rail opaque `color.surface.default`); role: owner sees Administration (X8) | Sticky; never hides the focused element (WCAG 2.4.11) |
| `PosterRow` | S06, S12, R2 | default, continue watching (with progress), reserved suggestions slot | loading (skeleton row), empty (row absent — continue watching, or the reserved slot until C2), nominal, overflowing (horizontal scroll with previous / next buttons on the web, D-pad on TV), partial (fewer cards than the width), error (row replaced by a one-line `InlineMessage` with retry), stale (served from cache, no mark: refreshed silently) | Heading is a link to the full list when one exists |
| `PosterGrid` | S07, S08 | default | loading, empty (`EmptyState`), nominal, overflowing (windowed past 200 items), error | Column count from `poster.width` and the gutter |
| `Hero` | S06 (D4), S09 | home, title | loading, nominal, partial (no backdrop → `color.surface.default`) | No autoplay (X5); text over `color.veil` gradient |
| `TitleSheet` | S09, S13 | library film, library series, discover | loading, nominal, partial (no synopsis, no cast, no trailer), error (X2), not found (S19 in-app) | Page on TV and phone, dialog over the grid on the web ≥ 1024 px |
| `Dialog` | Confirmations, forms | alert (destructive), form | open, submitting (primary button loading), error | Focus trapped, Escape closes, focus returns to the opener; history entry per ADR-0024 |
| `Sheet` | Track panel, phone menus, TV select | bottom (phone, player), side (web ≥ 1024 px) | open, closed | Same contract as `Dialog` |
| `Player` | S10, S11 | film, episode, trailer (no chip row, no progress saved) | starting, playing, paused, chrome hidden, track panel open, buffering, error, ended (no next episode on a child account), next-episode offer | [handoff § Player](handoff.md#player), ADR-0051 |
| `Scrubber` | `Player`, R3 | web, TV | rest, hover (time preview), focus-visible, pressed, dragged (thumb grows, time bubble), disabled (duration unknown: bar hidden, elapsed time only), loading (buffered range drawn) | `role="slider"` with `aria-valuetext` "12 min of 1 h 42"; arrows ±10 s |
| `NotificationPanel` | S14 | default | loading, empty, nominal (unread dot + weight), error | Opening marks as read (ADR-0030) |
| `AccountMenu` | S15 | owner, viewer | closed, open | Version shown (ADR-0022) |
| `AuthForm` | S01–S03 | sign in, setup, redeem | rest, submitting, error (wrong credentials, rate-limited with the wait, expired link) | One column, 400 px at most |
| `ProfileForm` | S05 | add, rename, delete confirm | rest, submitting, error (name taken, last profile) | — |
| `AdminTable` | S16 | libraries, accounts, devices, links, events | loading, empty (per tab), nominal, overflowing (long path or agent string wraps, never truncates an identifier), error | Becomes a list of cards under 768 px |
| `RemotePad` | R3 | transport, D-pad | playing, paused, TV offline (controls disabled + `InlineMessage`), loading | Targets 56 px; haptics out of scope |
| `NotFound` | S19 | server page, in-app | nominal | ADR-0025 |
| `LiveStatus` | Everywhere | polite, assertive | n/a — invisible; holds the last message only | One region per page, mounted before its first message |

## Not components

- Layout grids, gutters and the TV safe margin are tokens (`gutter.page`, `gutter.page-block`).
- The mockups of each screen belong to step 7 (#481).
