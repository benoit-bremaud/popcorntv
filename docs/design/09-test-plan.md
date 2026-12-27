# Prototype test plan — DVD case journey

How the household tries the redesign prototype before any code: who takes part, what they are
asked, what is observed, and what counts as a pass (#411, epic #401, step 9 of the
[study map](README.md)).

- Status: **proposed**, awaiting the owner's validation. No session has run.
- Date: 2026-12-27.
- Inputs: #411 (five tasks, think-aloud, severity 0–4, one iteration), #618 (DVD case journey),
  the [brief](../requirements/04-redesign-brief.md) (G3, G4, G7, G8, NFR-15), the
  [personas](../requirements/06-personas.md), the
  [screen inventory](../architecture/specs/redesign-screen-inventory.md) and the
  [TV focus map](wireframes/2026-12-18-tv-focus-map.md).
- Not read: the #618 study branch (`docs/618-dvd-case-journey`), not pushed on this date. The
  journey below follows the text of issue #618. Check §§ 4 and 5 against the validated mockups
  (#481) before the first session.

## 1. Goals

The test answers three questions:

1. Can each participant do the five everyday tasks of #411 without help?
2. Is the DVD case understood: pick it up, turn it over, play it or put it back?
3. Which problems must be fixed before the build (#400)?

With two or three people the results are qualitative: they show problems, not percentages.

**Not covered by this session**

| Subject | Where it is checked |
|---|---|
| Frame rate, CSS 3D against WebGL | #618, on the TV |
| Remote pass on the real Android / Google TV device (NFR-15 names #411) | To plan with the TV app (#417); a laptop plugged into the TV does not replace it |
| The other TV flows of F1–F19 (TV focus map § 5) | Owner's pass on the prototype where it covers them, otherwise #400 |
| Phone remote (J1, flow F11) | #418 |
| Screen reader, contrast, axe | Mockup review (#481), then #400 |

## 2. Participants and roles

| ID | Who | Tasks | Counts for C2 (§ 7) |
|---|---|---|---|
| UT1 | An adult relative who has not seen the mockups | T1–T5 | Yes |
| UT2 (optional) | A second adult relative, or a child aged 6–13 with a parent's consent | Adult: T1–T5. Child: the short T1 of § 4, then T2 | Adult only |
| UT0 | The owner, last | T1–T5 | Only if another adult moderates; reported apart, since the owner knows the design |

| Role | Who | Does |
|---|---|---|
| Moderator | The owner; for UT0, another adult. Without one, UT0 is a walkthrough that finds problems and does not count for C2 | Reads the script, gives the tasks, stays silent, gives hints only as § 5 allows |
| Note-taker | A second adult when one is available, otherwise the moderator right after each task | Fills the private session sheet of § 8 |

One participant at a time, the others out of the room; a child's parent may stay, silent.
Relatives go before the owner, so the owner's comments do not influence them.

**Privacy.** The repository is public, so the rules of the
[interviews](../requirements/05-discovery-interviews.md#1-privacy) apply: an ID and an age band
only, never a name, a recording or a verbatim note in the repository. The raw sheets stay with
the owner and are deleted once the report is validated. A child takes part only if the parent and
the child both agree.

## 3. Setup

- **Screen**: the living-room TV or projector at 1920 × 1080, seen from the usual seat (about
  3 m). Interface in French.
- **Input**: arrows, OK and Back only. On a keyboard, OK is Enter and Back is Escape: put a
  sticker on both keys.
- **Duration**: about 30 minutes for an adult, 15 for a child.

The prototype decides how the keys work:

| Prototype | How the participant controls it | What it cannot tell |
|---|---|---|
| Playable (the one kept by #618), on a laptop plugged into the TV | A remote or a small keyboard | The real TV device, its remote and its speed |
| Clickable Penpot boards | The participant says the key ("right", "OK", "back"); the moderator clicks for them | Remote comfort, speed, and the real turning animation |

Use the playable prototype for the shelf and the case (T1) whenever it exists: a Penpot board
changes screen but does not show the case turning as the product will. In Penpot, put all the
boards of one flow on the same page: the viewer only navigates inside the current page.

**Content the prototype needs**

- A shelf of at least ten films, including two comedies under 90 minutes; the running time is
  printed on the back of the case (#618).
- One case with a missing poster and one with a long synopsis, left on the shelf without comment.
- One series stopped in the middle of an episode, with English and French audio.
- One film with a local trailer.
- One title that is not in the library, reachable from Discover.
- For a child, only titles suitable for their age.

**Checks before the first session** (by the owner, pass or fail; fix any failure first)

- [ ] The mockups (#481) and the prototype are validated by the owner.
- [ ] Each task can be completed from its starting screen, and its shortest path is written in § 4.
- [ ] G3: one activation from *Continue watching* to playing; at most two from the home screen
      for a film (pick up, then Play on the front). An activation is a press on OK.
- [ ] The four checks of the [TV focus map § 5](wireframes/2026-12-18-tv-focus-map.md#5-checks-for-the-prototype-test-411)
      pass on the screens used. With Penpot boards, record the focus checks as "not testable".
- [ ] Back from a picked-up case puts it back in the same place, with the focus on it.
- [ ] Reduced motion: no travel and no rotation, and the back of the case can still be read (G7).
- [ ] One full rehearsal has been timed; the time limits of § 5 are adjusted to it.

## 4. Tasks

Read the French sentence aloud, word for word. It avoids the labels on the screen, so it does not
give the answer. Always run T1 first: it is the only first contact with the shelf.

| Task | Read aloud | Start | Done when | Screens, flow | Shortest path |
|---|---|---|---|---|---|
| **T1a** Find a film | « Trouve un film drôle qui dure moins d'une heure et demie. Dis-moi quand tu l'as. » | Home (S06), shelf | The participant names a comedy under 90 minutes after reading its running time | S06, case front and back; F4 | *to fill* |
| **T1b** Change your mind, then play | « Finalement, tu en préfères un autre. Choisis-le et lance-le. » | The case of T1a, still in hand | The first case is back on the shelf and another film plays | Case, shelf, S10; F4 | *to fill* |
| **T2** Resume a series | « Hier soir, tu as commencé une série. Continue là où tu en étais. » | Home (S06) | The right episode plays from the saved position | S06, S10; F3 | *to fill* |
| **T3** Change the audio language | « L'épisode est en anglais. Tu veux l'entendre en français. » | Player (S10), playing | French audio is selected and the episode goes on | S10, track panel; F6 extended to audio | *to fill* |
| **T4** Watch a trailer | « Le film *[title]* t'intrigue. Sans lancer le film lui-même, trouve un extrait à regarder, puis reviens au film. » | Home (S06), shelf | The trailer plays, then the participant is back on the title | S09 or case, S11; F7 | *to fill* |
| **T5** Add to the list | « On t'a parlé de *[title]*. Pas ce soir, mais tu veux le retrouver facilement plus tard. » | Discover (S12) | The title is in the wishlist | S12, S13; F8 | *to fill* |

T1 counts as one task: it is unaided only when T1a and T1b both are.

**Short T1 for a child**, instead of T1a and T1b: « Choisis un film qui te plaît et lance-le. »
It is done when a film plays. Turning the case over is noted if it happens, not expected.

**Script**

1. Welcome: « On teste l'application, pas toi. Il n'y a pas de mauvaise réponse. Dis à voix haute
   ce que tu regardes, ce que tu cherches et ce que tu crois qu'il va se passer. Tu peux arrêter
   quand tu veux. Je prends des notes sans ton nom ; seul un résumé sera gardé et publié. »
2. The controls. Playable prototype: « Tu as les flèches, OK pour choisir, et cette touche pour
   revenir en arrière. » Penpot: « Dis-moi la touche sur laquelle tu appuierais : une flèche, OK
   ou retour. J'appuie pour toi. »
3. First look, before T1, ten seconds without touching anything: « Qu'est-ce que tu vois ?
   Qu'est-ce que tu ferais en premier ? »
4. The tasks, one at a time, from the starting screen of each.
5. Questions at the end:
   - « Qu'est-ce qui t'a le plus gêné ? Et le plus plu ? »
   - « Raconte-moi comment tu as trouvé la durée du film. »
   - « Le mouvement du boîtier : agréable, trop lent, trop rapide, gênant ? »
   - « Est-ce que tu arrivais à tout lire depuis ta place ? »
   - « Tu l'utiliserais un soir de semaine ? Pourquoi ? »

If a participant feels dizzy or uncomfortable, stop the animation, note it, and continue with
reduced motion.

## 5. What to observe

**Result of each task**

| Result | Meaning |
|---|---|
| Unaided | Done without a hint; a neutral question ("what are you looking for?") is not a hint |
| Aided | Done after one hint that names a place, never the key to press |
| Failed | Gives up, needs a second hint, reaches the time limit without progress, or believes it is done when it is not |

Time limits: 5 minutes for T1a, 3 minutes for T1b and for each other task. A participant who is
still progressing at the limit may finish; note the time, it is not a failure.

Give the hint only when the participant asks for help or has been stuck for 30 seconds. Also note
the time, the number of OK presses against the shortest path, wrong turns and presses on Back.

**DVD case, watched during T1 and again in T4**

| ID | Expected behaviour | Sign of a problem |
|---|---|---|
| D1 | Understands that a case can be picked up | Looks for a menu, or waits |
| D2 | Turns the case over without a hint | Looks for the running time elsewhere, or says it is missing |
| D3 | Reads the back from the sofa | Leans forward, squints, skips the text |
| D4 | Puts the case back with Back and knows where it is on the shelf | Fears losing the place, goes back to Home |
| D5 | Plays from the face being shown | Turns the case over again only to find Play |
| D6 | Accepts the animation the third time as well as the first | Presses again during the movement, sighs, looks away |

**On every screen**: does the participant know where the focus is, what OK will do, and how to go
back? Which words are misread or not understood?

## 6. Severity

Every problem gets one row and a score on Nielsen's scale (#411), from how often it happens, how
much it blocks, and whether it comes back once known.

| Score | Meaning | Action |
|---:|---|---|
| 0 | Not a usability problem | None |
| 1 | Cosmetic | Fix if time allows |
| 2 | Minor | Listed for #400 |
| 3 | Major | Fix before the build, then re-test |
| 4 | Blocks the use | Fix before the build, then re-test |

A failed task gives at least one problem scored 3 or more; an aided task, at least one scored 2 or
more. So one failed task is enough to miss C1 (§ 7), even when 4 tasks of 5 are unaided.
The owner scores once all the sessions are over, not between two participants.

## 7. Success criteria

| ID | Criterion | Source |
|---|---|---|
| C1 | No open problem scored 3 or 4 | #411 |
| C2 | Each adult who counts (§ 2) does at least 4 of the 5 tasks unaided | Threshold of brief G8, applied early |
| C3 | Every adult relative turns the case over without a hint in T1 (D2) | Proposed here, for the owner to validate |
| C4 | Nobody has to stop because of the animation | Proposed here, from G7 |

**After the sessions**

1. All criteria met: the owner validates the report and #411 can close.
2. Otherwise: fix the problems scored 3 or 4 and whatever made C2, C3 or C4 fail, then re-test
   only the tasks concerned, **once**. Prefer someone who has not seen the prototype; with the
   same person, wait at least a week and record that the result may be too good.
3. Reading the re-test: C1 needs every 3 and 4 closed. C2 is met when every re-tested task is
   unaided. C3 can only be re-tested with someone new; otherwise write "not re-testable".
4. Still not met: the owner chooses another design or accepts the limit, and the decision goes to
   `PROJECT_LOG.md`. Accepting a problem scored 3 or 4 also means changing the "Done when" of #411.

G8 itself is measured on the built interface in #400; this test does not replace it.

## 8. Results template

Two parts: a private sheet per participant, never committed, and the public report. Leave "not
tested" where a task did not run; never fill a cell from memory.

### 8.1 Session sheet (private, one per participant)

- Participant ID, age band, date, prototype version.
- First look: what they see, what they would do first.

| Task | Result (unaided / aided / failed) | Time | OK presses / shortest | Wrong turns, Back presses | Hint given | What happened |
|---|---|---|---|---|---|---|
| T1a | | | | | | |
| T1b | | | | | | |
| T2 | | | | | | |
| T3 | | | | | | |
| T4 | | | | | | |
| T5 | | | | | | |

- D1–D6: yes, no or not seen, with a word of context.
- Focus lost, OK or Back misunderstood, words misread.
- Animation stopped for comfort: yes / no.
- Answers to the five final questions.

### 8.2 Report (public)

Copy this part into `docs/architecture/qa/<date>-issue-411-prototype-test.md` (#411). Rephrase
every observation and group it by problem; no quote, no name, nothing that identifies a relative.

**Session**

| Field | Value |
|---|---|
| Date | |
| Prototype and version | playable (commit) / Penpot (file, page, date) |
| Screen, distance, input | |
| Participants | UT1 age band · UT2 age band · UT0 owner (moderated: yes / no) |
| Changes to this plan | |

**Results per task** (unaided / aided / failed / not tested)

| Task | UT1 | UT2 | UT0 |
|---|---|---|---|
| T1 Find, change, play | | | |
| T2 Resume a series | | | |
| T3 Audio language | | | |
| T4 Trailer | | | |
| T5 Add to the list | | | |
| **Unaided, out of 5** | | | |

**DVD case** (yes / no / not seen)

| ID | UT1 | UT2 | UT0 |
|---|---|---|---|
| D1 Picks up | | | |
| D2 Turns over unaided | | | |
| D3 Reads the back | | | |
| D4 Puts back, keeps the place | | | |
| D5 Plays from either face | | | |
| D6 Animation accepted | | | |

**Problems**

| # | Screen, task | What happened | Seen by (count) | Severity 0–4 | Fix | Re-test |
|---|---|---|---:|---:|---|---|
| 1 | | | | | | |

**Verdict**

| Criterion | First round | After the re-test |
|---|---|---|
| C1 No open 3 or 4 | | |
| C2 At least 4 of 5 unaided, each adult who counts | | |
| C3 Case turned over unaided | | |
| C4 Animation tolerated | | |

What people liked, and words to change: *summary*.

Owner validation: *date, decision*.

## 9. Open points

- **Prototype form**: #411 asks for a clickable Penpot prototype; #618 also builds playable ones.
  This plan works with both (§ 3) and recommends the playable one for T1.
- **Report location**: #411 says `docs/architecture/qa/`, the study map said
  `09-test-report.md`. This plan follows the issue.
- **Where things sit**: #618 does not say which screen holds the shelf, nor where the trailer and
  the wishlist go on a DVD case. T1, T2 and T4 assume the shelf is on Home, and T5 starts from
  Discover, until the mockups settle it.
- **Audio language**: no flow of the inventory covers it (F6 names subtitles only), although #411
  tests it.
