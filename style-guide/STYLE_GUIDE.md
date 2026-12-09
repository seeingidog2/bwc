# Style guide: Evidence Room

The overlay system for narrated bodycam case reconstructions. It is a reference for editors and the contract the render pipeline follows. Every number here comes from `src/theme/tokens.ts` and `src/theme/safe.ts`. The gallery's `#/style-guide` page renders the same tokens live, with measured contrast and every do/don't still.

**The one idea:** overlays are evidence labels, not decoration. They tell the viewer where, when, who and how sure we are, and then get out of the way of the footage.

---

## 1. Type

| Role | Font | Why |
|---|---|---|
| Words (headlines, captions, labels) | **IBM Plex Sans Condensed** 400–700 | Condensed gets more words per line in the caption band without dropping the size. Open apertures and a tall x-height survive heavy compression, grain and blur. Distinct `Il1` and `0O` shapes. Free (OFL). |
| Anything from the record (times, statutes, case numbers, CAD, speeds) | **IBM Plex Mono** 400–600 | Mono means "this came from the record", not from us. Tabular figures keep ticking clocks and counters from jittering. |

Scale: base **30 px at 1080p**, ratio **1.25** (`typeSize(step)`).

| step | px | used for |
|---|---|---|
| +7 | 143 | time-jump card counter |
| +4 | 73 | case title |
| +3 | 59 | city headline, outcome disposition |
| +1 | 38 | captions, call caption |
| 0 | 30 | body lines, people, charges |
| −1 | 24 | record lines (mono) |
| −2 | 19 | eyebrows, speaker tags, badges |
| −3 | 15 | small tags (freeze, muted, HUD source) |

Rules:
- Nothing below 15 px at 1080p. Corner-map street labels are the floor (15 px).
- Caps only for short labels (eyebrows, tags, badges), with 0.14em tracking. Sentences are never set in all caps.
- Text is never pure `#FFF` on footage. Warm off-white `ink #ECEAE3` halates less next to headlights and flashlights.
- Italic means one thing: narration (the video's own voice) and editorial notes (presumption lines, how material is handled).

## 2. Color

One accent, and sides coded by **color + shape + label**, never color alone.

| token | value | on slab over dark footage | on slab over a blown headlight | use |
|---|---|---|---|---|
| `ink` | `#ECEAE3` | 16.0:1 | 9.2:1 | all primary text |
| `inkMuted` | `#A9A79F` | 8.0:1 | 4.6:1 | record lines, secondary text (the minimum for text) |
| `inkFaint` | `#6F6E69` | 3.8:1 | 2.2:1 | **never text on footage**: hairlines and decoration only |
| `accent` / `subject` | `#F2B33D` | 10.4:1 | 5.9:1 | the one accent (rules, eyebrows, active state), and the suspect |
| `unit` | `#9EC5E8` | 10.7:1 | 6.1:1 | law enforcement and agency |
| `surface` | `rgba(14,15,16,.80)` | | | every slab behind text |

- **Sides:**

  | Side | Color | Shape | Label |
  |---|---|---|---|
  | subject (charged suspect) | amber | ◆ diamond | role, e.g. "Driver" |
  | agency (deputies, dispatch) | pale blue | ■ square / ring | role and unit |
  | civilian (callers, witnesses, uncharged passengers) | ink | ● circle | role |

  Amber vs. pale blue stays distinct under deuteranopia and protanopia.
- **No red or blue as UI colors.** They read as emergency lights on police footage and turn the video into a siren. Red appears only in the guide's "don't" labels.
- Contrast is measured against worst-case footage (a white headlight behind an 80% slab), not against a dark background. Live numbers are on `#/style-guide`.

## 3. Safe areas

| Frame | Insets (T / R / B / L) | Notes |
|---|---|---|
| 16:9 1920×1080 | 54 / 96 / 54 / 96 (5% title-safe) | Captions sit 110 px from the bottom, above the chapter line (38 px). |
| 9:16 1080×1920 (Shorts) | 220 / 150 / 420 / 60 | The YouTube UI covers the top bar, the right action rail and the bottom title block. |

- The device's own burn-in (timestamp or serial) is **not** reserved. The corner map may cover it (D12). Our own overlays carry incident-local time wherever time matters.
- 16:9 zones:

  | Zone | What goes there |
  |---|---|
  | Top-right | map / PiP inset, with the speed HUD under it |
  | Top-left | CAD panel, freeze tag |
  | Top-center | time-jump tag |
  | Lower-left | location lower-third |
  | Bottom-center | captions, with the mute tag above them |
  | Bottom edge | chapter line |

  Because each zone has an owner, overlays never collide when used within budget.
- 9:16: insets become full-width top bands, and multi-angle stacks two tiles.

## 4. Motion

| | value |
|---|---|
| enter | 9 frames (300 ms) |
| exit | 7 frames (233 ms) |
| stagger between lines | 3 frames |
| easing | `cubic-bezier(0.2, 0, 0, 1)`: fast out, soft landing |

- No bounce, overshoot, spin or flash. Overlays move at most 16 px: they slide a little and fade, and never fly across the footage.
- Slabs wipe from their accent rule, then the lines stagger in.
- Animation that carries information is fine. Examples: the time-jump counter rolling up to the true gap, the map route drawing on, CAD text typing at the record's pace, the callout circle drawing around its target.
- Maps and redaction tracks are pure functions of time. Re-renders are identical, zoom never snaps, and redaction never lags.
- Nothing flashes more than 3 times per second (photosensitivity).

## 5. Overlay budget: less is more

1. **Footage first.** At most **two persistent** overlays (map, chapter line, speed HUD) plus captions.
2. **One transient at a time** (lower-third, time jump, CAD panel, callout). Queue them; never stack them.
3. **Full-screen cards** (advisory, case file, 911, outcome, time-jump card) replace everything else while they're up.
4. **One inset at a time:** corner map *or* PiP, never both.
5. If the moment is about what's in the frame (a callout, a use-of-force moment), drop the map and HUD for it.

| Do | Don't |
|---|---|
| ![](samples/style-guide/Budget-do.f0045.png) Map + captions + collapsed chapter line. | ![](samples/style-guide/Dont-budget.f0045.png) Six overlays: the footage is the least visible thing on screen. |

## 6. Honesty rules (they apply to every component)

- **Time:** cuts that skip time are marked, rounded *down* ("+4 min" for 4:50), with the exact before → after clock. Freeze frames are tagged "Frame frozen".
- **Numbers:** speed appears only where a source supports it. Estimates are dashed, prefixed "≈", rounded to 5 and labeled; with no data there is no number.
- **People:** roles, not faces or names, for anyone not publicly charged. Charges are tagged **ALLEGED**, and the presumption-of-innocence line is part of the card. Uncharged passengers are civilians (ink), not subjects (amber).
- **Sources:** every angle is badged, the outcome card cites the court, case number and date, and the map carries its data attribution.
- **Muting and redaction** look deliberate: a quiet cue exactly as long as the mute, and padded, smoothed redaction that never slips.

## 7. Components: do / don't

Each "don't" is rendered either from our own component with bad inputs (so the failure is real) or as a small mock of a common genre habit. Sources: `src/guide/donts.tsx`; pairs: `src/guide/pairs.ts`.

| # | Do | Don't |
|---|---|---|
| 01 Map inset | ![](samples/map-inset/MapInset-corner.f0200.png) 29% wide, top-right. Every marker tagged; shape and color both differ. | ![](samples/style-guide/Dont-map-inset.f0045.png) Oversized and unlabeled: hides the footage it explains. |
| 02 Location | ![](samples/location-lower-third/LocationLowerThird.f0075.png) Slab, city headline, one mono record line. Once per scene. | ![](samples/style-guide/Dont-location-lower-third.f0045.png) Pure white, no slab, coordinates and weather. |
| 03 Chapter bar | ![](samples/chapter-bar/ChapterBar-transition.f0060.png) Card on chapter change, then a 3 px line. | ![](samples/style-guide/Dont-chapter-bar.f0045.png) Heavy, always on, siren colors. |
| 04 Time jump | ![](samples/time-jump/TimeJump-inline.f0050.png) Exact, rounded down, before → after clock. | ![](samples/style-guide/Dont-time-jump.f0045.png) "Moments later": vague and often false. |
| 05 Split / PiP | ![](samples/multi-angle/MultiAngle-grid4.f0120.png) Every tile badged; active = outline + inverted badge + audio glyph. | ![](samples/style-guide/Dont-multi-angle.f0045.png) No badges; active shown by a red border only. |
| 06 911 call | ![](samples/call-visualizer/CallVisualizer.f0420.png) Speaker by color, shape and name; calm meter. | ![](samples/style-guide/Dont-call-visualizer.f0045.png) Red pulsing waveform, no speaker, shouting. |
| 07 CAD | ![](samples/cad-ticker/CadTicker-panel.f0330.png) Last four entries, newest bright. | ![](samples/style-guide/Dont-cad-ticker.f0045.png) Full-screen "hacker terminal". |
| 08 Case file | ![](samples/case-file-card/CaseFileCard.f0120.png) Roles, ALLEGED tag, presumption line. | ![](samples/style-guide/Dont-case-file-card.f0045.png) Charges styled as a verdict. |
| 09 Outcome | ![](samples/outcome-card/OutcomeCard.f0120.png) Disposition as recorded, sentence, source line. | ![](samples/style-guide/Dont-outcome-card.f0045.png) Editorial headline with no source. |
| 10 Callout | ![](samples/callout/Callout-circle.f0090.png) Tagged freeze, push in, one circle, plain label. | ![](samples/style-guide/Dont-callout.f0045.png) Clip-art arrow on moving footage. |
| 11 Speed HUD | ![](samples/speed-hud/SpeedHud-estimated.f0120.png) Measured is solid; an estimate is dashed and "≈". | ![](samples/style-guide/Dont-speed-hud.f0045.png) An estimate shown as a GPS measurement. |
| 12 Captions | ![](samples/captions/Captions-scene.f0210.png) Slab, speaker tag in side color, muted word as a flat line. | ![](samples/style-guide/Dont-captions.f0045.png) Shadow-only caps, no speaker, "H***". |
| 13 Redaction | ![](samples/redaction/Redaction-blur.f0150.png) 30% padding + smoothing. | ![](samples/style-guide/Dont-redaction.f0045.png) Tight raw tracker box: edges leak. |
| 14 Mute | ![](samples/mute-indicator/MuteIndicator-captions.f0092.png) Small tag, exactly the mute window. | ![](samples/style-guide/Dont-mute-indicator.f0045.png) A "BLEEP" stamp. |
| 15 Advisory | ![](samples/advisory-card/AdvisoryCard.f0150.png) Contents + handling, calmly. | ![](samples/style-guide/Dont-advisory-card.f0045.png) Flashing warnings, all-caps alarm. |

## 8. Per-component rules (short)

| Component | Rules |
|---|---|
| Map inset | Corner = 29% of width, top-right. Suspect = amber diamond (tag above); unit = blue ring (tag below). Label only the streets on the route and major roads, one label per name. Always show the attribution. Use `full` for the establishing shot. |
| Location lower-third | Once per scene, 4–5 s. Local time with the zone abbreviation. |
| Chapter bar | Only acts that occur. Card shows for 4 s on each change, then a line. |
| Time jump | `inline` for gaps under 1 h in the same scene; `card` for longer gaps or scene changes. Multi-day gaps count calendar days. |
| Split / PiP | Tiles never move when the active angle changes (PiP cuts). Audio follows the active angle. |
| 911 call | Over a blurred, dimmed still (32% brightness). Caller = circle/ink; dispatcher = square/blue. Real audio drives the meter when available. |
| CAD | Mono throughout. Time compression (`rate`) is allowed; entry order and times stay true. |
| Case file / outcome | Full-screen. Cite the source. Never a filled "charged" style. |
| Callout | One detail per freeze, a label under 8 words, zoom ≤ 3×. |
| Speed HUD | Under the corner map. Hide it when samples are more than 60 s apart (real GPS is about 1 Hz). |
| Captions | Dialogue: left-aligned slab, colored rule, speaker tag. Narration: centered italic, no tag. Two lines max. |
| Redaction | Default blur; pixelate for screens/documents if preferred; a bar where blur could be reversed or the content must be fully hidden. Pad 30%, smooth ±0.3 s. |
| Mute | Tag above captions for the mute window ± 0.25 s; a flat line at x-height in the caption text. |
| Advisory | First thing in the video, about 6 s, no iconography. |

## 9. Feeding the components

Every component's props come from the case file (`fixtures/*.json`, `src/schema/casefile.ts`) through `src/derive.ts` (D9), plus an edit plan for video-time decisions (D8):

| Component | Derive function |
|---|---|
| Map inset | `mapInsetFromCase` |
| Location lower-third | `locationFromCase` |
| Chapter bar | `chapterBarFromCase` |
| Time jump | `timeJumpFromCase` |
| Split / PiP | `multiAngleFromCase` |
| 911 call | `callFromCase` |
| CAD ticker | `cadFromCase` |
| Case-file card | `caseFileCardFromCase` |
| Outcome card | `outcomeFromCase` |
| Callout | `calloutFromCase` |
| Speed HUD | `speedFromCase` |
| Captions | `captionsFromCase` |
| Redaction | `redactionFromCase` |
| Mute indicator | `muteFromCase` |
| Advisory card | `advisoryFromCase` |

`npm run render -- --props=file.json <sampleId>` renders any sample with your own props.
