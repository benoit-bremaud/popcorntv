# Accessibility review

Review of the design system against WCAG 2.2 level AA (the target of the redesign brief), before
any screen is drawn at high fidelity.

- Scope: tokens, components and behaviour rules. Each mocked screen is reviewed again in #481 and
  the built interface in #400 (axe, keyboard, screen reader) and #411 (user tests).
- Method: computed contrast, simulated colour-vision deficiency, and a criterion-by-criterion
  read of the [component inventory](component-inventory.md) and the [handoff](handoff.md).

## Contrast

Computed from the tokens by `scripts/check-design-tokens.mjs`, which runs in the local gate and
fails on any pair under its threshold: [contrast table](contrast-table.generated.md).

- 47 pairs, 0 failing: text 4.5:1 (SC 1.4.3), control boundaries, focus ring and graphics 3:1
  (SC 1.4.11).
- Lowest text pair: initial on the green avatar, 5.13:1. Lowest non-text pair: control
  boundary on the raised surface, 3.89:1.
- Two pairs carry no threshold, each with its reason in `contrast-pairs.json`: the disabled label
  (2.29:1, exempt under SC 1.4.3) and the progress track on its surface (1.35:1, decorative: the
  fill and the text value carry the information).
- `color.border.subtle` is a separator only; a control boundary uses `color.border.strong`
  (3.89:1 at worst).
- Translucent colours (`color.scrim`, `color.veil`, `color.hover-overlay`, `color.glass.fill`,
  `color.glass.edge`) have no fixed ratio and the checker refuses them in a pair. Text over an
  image always sits on `color.veil` (92 % of the background colour) or on `color.glass.fill`
  (88 %). Worst case, a white picture behind: muted text 6.73:1 on the veil, 5.19:1 on the glass;
  each mockup in #481 is checked against it.

## Colour-vision deficiency

Simulated with the Machado 2009 matrices at full severity; distance in OKLab between the two
simulated colours (below about 0.1 they read as one hue).

| Pair | Deuteranopia | Consequence |
|---|---:|---|
| Success text / danger text | 0.052 | Indistinguishable by hue |
| Primary action (cyan) / info text | 0.049 | Indistinguishable by hue |
| Link text (cyan) / info text | 0.097 | Close; links are underlined |

Rule that follows (SC 1.4.1): **no state is carried by colour alone.**

- Status: every `InlineMessage`, `Toast` and field error has an icon of a distinct shape and a
  text.
- Selected: a `Chip` adds a check icon, a `Tabs` item an underline and a heavier weight, a
  `ProfileTile` a label.
- Watched and kids badges: a glyph and a text alternative.
- Focus: a ring, never a colour change of the component.
- Links in running text are underlined.

## Focus

- Ring: `color.focus.ring` (cyan), `focus.ring-width` 3 px web / 5 px TV, separated from the
  component by a `focus.ring-offset` gap of `color.focus.gap`. Ring against gap 13.18:1, against
  a surface 10.85:1; on a cyan control the ring is `color.focus.ring-on-action` (ink, 17.99:1
  against its gap), so focus never reads as a bigger fill (SC 2.4.7; exceeds SC 2.4.13 AAA: thicker than 2 px, 3:1 against the
  unfocused state).
- `:focus-visible` on the web; always visible on the TV, where focus is the pointer.
- The focused poster grows by `scale.focus`; under reduced motion the ring alone marks it.
- Focus not obscured (SC 2.4.11): the sticky header and the player chrome never cover the
  focused element; a row scrolls the focused card fully into view, including its ring.
- Order follows reading order; a `Dialog`, `Sheet` or `Menu` traps focus, closes on Escape / Back
  and returns focus to its opener; a deleted item hands focus to its neighbour.
- One skip link, "Aller au contenu" / "Skip to content", first in the tab order on the web.

## Target size

- `target.min` 44 px on the web and the phone (above the 24 px of SC 2.5.8), 72 px on the TV;
  the phone remote uses 56 px.
- A glyph smaller than the target keeps a hit area of `target.min`; adjacent targets are
  `space.2` apart at least.
- The scrubber is 6 px (web) / 10 px (TV) high with a hit area of `target.min`, and every seek
  has a single-key or single-press alternative (SC 2.5.7 dragging movements).

## Keyboard and remote

- Every action is reachable by keyboard on the web and by D-pad, OK and Back on the TV
  (SC 2.1.1); no keyboard trap outside modal layers (SC 2.1.2).
- Player single-key shortcuts (Space, K, F, M, C, arrows) are active only while the player has
  focus (SC 2.1.4).
- Radio groups, tabs and menus use roving focus with arrow keys; rows of posters are plain links
  in tab order on the web and spatial navigation on the TV.

## Motion and time

- `prefers-reduced-motion: reduce`: no scale, no glow, no slide, no skeleton shimmer, no spinner rotation
  (static icon + text); opacity changes of `duration.ui` at most remain. This goes beyond AA
  (SC 2.3.3 is AAA) at no cost.
- Nothing flashes more than three times a second (SC 2.3.1); no video or trailer plays without
  an action (SC 1.4.2, 2.2.2).
- Timed elements (SC 2.2.1): a `Toast` stays while hovered or focused and its content is also
  in the live region; the next-episode countdown (10 s) can be cancelled, is switched off per
  profile and a child account gets no offer at all; the player chrome hiding after 3 s loses no
  information and returns on any input; a pairing code that expires offers "New code".

## Text and layout

- Body text 16 px on the web, 28 px on the TV (read at about 3 m); nothing under 14 px / 24 px (brief G6).
  Inter's large x-height keeps 28 px legible at 3 m; the high-fidelity mockups (#481) check it on
  the focused poster and the player.
- Sizes ship in `rem`; the layout holds at 200 % zoom (SC 1.4.4) and reflows at 320 CSS px
  without horizontal scrolling, poster rows excepted as two-dimensional content (SC 1.4.10).
- Text spacing overrides (SC 1.4.12) are absorbed: no fixed-height text container; clamped
  texts (card title, synopsis) keep their full value in the accessible name or behind "more".
- French strings size the layouts ([UX writing](ux-writing.md#length-check)).
- TV: nothing interactive or textual inside the 5 % safe margin.

## Names, roles and announcements

- Native elements first: `button`, `a`, `input`, `select`, `dialog`; ARIA only for the scrubber
  (`slider`), tabs, menus and the live region.
- Every icon-only control has an accessible name that starts with its visible label when it has
  one (SC 2.5.3); the page language and the language of a string in another language are set
  (SC 3.1.1, 3.1.2).
- Loading, results count, save and playback state are announced through the single `LiveStatus`
  region (SC 4.1.3); a field error is linked with `aria-describedby` and announced, and says how
  to fix it (SC 3.3.1, 3.3.3).
- Sign-in accepts paste and password managers; no puzzle (SC 3.3.8). The TV pairing code is
  typed on the phone, never on the TV.
- Navigation and component names are identical on every screen (SC 3.2.3, 3.2.4).

## Open points

| Point | Why open | Where it closes |
|---|---|---|
| Text over real artwork | Depends on the image under the veil | #481, per mockup |
| Screen reader on the TV shell | No TV build yet | #400, #411 |
| Subtitle rendering (size, background) | Browser `::cue` styling varies; TV to measure | #400 |
| Spatial navigation order in mixed layouts | Needs the real screens | #481, then #400 |
| Tritan and protan simulations of every status pair | Only the two closest deutan pairs are recorded here | #481 review |
