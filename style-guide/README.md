# bwc-overlays

Remotion components for on-screen overlays in bodycam case reconstructions, plus the style guide.
The same React code renders in the gallery and in production videos. All fixture data is fictional.
Direction: **Evidence Room** (see `DIRECTIONS.md`).

```bash
npm install
npm run gallery                          # http://localhost:5199: per-component Player + props panel + #/style-guide
npm run studio                           # same samples in Remotion Studio
npm run render                           # every sample -> samples/<component>/ (MP4 + PNG stills)
npm run render -- map-inset              # one component;  -- MapInset-corner  for one sample
npm run render -- --props=p.json MapInset-corner   # merge props over a sample (pipeline use)
npm run typecheck
node scripts/fetch-basemap.mjs case.json case.basemap.json   # real cases only (OSM via Overpass)
```

| Path | What |
|---|---|
| `src/schema/casefile.ts` | Case-file schema (incident clock, people by role, sources, timeline, transcript, CAD, route, charges, outcome) |
| `src/derive.ts` | **Pipeline contract**: case file (+ basemap / edit plan) → component props |
| `src/components/*` | Components, each exporting a zod schema |
| `src/theme/` | Tokens and safe areas (16:9, 9:16) |
| `src/registry.tsx`, `src/samples.json` | Samples shown in the gallery and Studio, and rendered by the script |
| `fixtures/` | Case file, edit plan, synthetic basemap |
| `gallery/` | Vite gallery app |
| `DECISIONS.md`, `OBSERVATIONS.md`, `DIRECTIONS.md` | Trade-offs, your viewing notes (read every iteration), direction rationale |

## Components built

1. **Map inset** (`MapInset`): `variant: corner | half | full`. Corner sits top-right at title-safe, over the device burn-in (or any corner). Auto-zoom follows the suspect track with nearby units. The trail draws in the subject color with a dark casing, and units are dashed pale blue. Shapes differ too (diamond vs. ring) and every marker is tagged. Street labels: route streets beside the trail, major roads, one per name. The header carries the incident-local clock; the footer has a scale bar and attribution. `full` is the establishing shot: whole route, slow push-in, pins that appear when their event happens, distance and duration.
2. **Location lower-third** (`LocationLowerThird`): city headline, optional cross streets, record line in mono (county · date · local time with zone). Wipes in from the accent rule, lines staggered.
3. **Chapter bar** (`ChapterBar`): proportional (or equal) acts, with the playhead in video time. In `transition` mode it shows an act card ("03 ESCALATION") and labels for 4 s after each chapter change, then collapses to a 3px line.
4. **Time-jump marker** (`TimeJump`): `variant: inline | card`. Says how much incident time a cut skipped, rounded *down* ("+4 min" for 4:50), with the exact before → after clock in mono. Multi-day gaps count local calendar days so the number agrees with the dates shown. `inline` is a small tag at top-center; `card` dims the footage and rolls a counter up (scene changes, arrest → court). `timeJumpFromCase` picks `card` for gaps of an hour or more.
5. **Split-screen / PiP** (`MultiAngle`): `layout: split | pip | grid` for 2–4 angles synced by each source's `offset`. Badges come from `sources[].badge`. The active angle (whose audio plays) gets an accent outline, an inverted badge and an audio glyph; the others dim slightly, so color isn't the only cue. Tiles never move when the active angle changes; PiP cuts like an edit. 9:16 stacks the active angle and one other, in list order. Footage comes from `src` per angle (`OffthreadVideo`, trimmed by offset, volume follows the active angle); unmapped sources get a stand-in plate.
6. **911 call visualizer** (`CallVisualizer`): rolling level meter colored by speaker (caller = warm white circle, dispatcher = pale blue square), speaker list, live caption that reveals words as spoken (muted words are a gray bar), call clock and the call's local date and time, over a blurred, dimmed still. With `audioSrc` the meter reads the real audio; without one it is synthesized from transcript timing.
7. **CAD ticker** (`CadTicker`): `panel` (last N entries, top-left) or `line` (newest only). Entries type in when the incident clock reaches them; `rate` compresses dispatch time without reordering it.
8. **Case-file card** (`CaseFileCard`): title, type, place, agency; people by role with side shape + color; charges with statute and degree under an outlined ALLEGED tag; the presumption line is part of the card.
9. **Outcome card** (`OutcomeCard`): status, disposition, sentence (split into lines), and a source line (court · case number · date). `pending` shows the presumption line.
10. **Callout** (`Callout`): freezes on `annotation.t` (tagged "Frame frozen"), pushes in toward the detail, dims the rest, draws a circle/arrow/box, adds a label. Annotations live in the case file.
11. **Speed HUD** (`SpeedHud`): under the corner map. GPS/radar is solid and exact; report/estimated is dashed, "≈", rounded to 5. It hides wherever supported samples are more than `maxGap` apart.
12. **Captions** (`Captions`): dialogue (slab, side-colored rule, speaker tag) vs. narration (centered italic, no tag). Muted words render as a flat line.
13. **Redaction** (`Redaction`, `RedactionCompare`): blur, pixelate or bar over tracked regions from the case file. Faces get a soft ellipse; plates and screens get a rounded rectangle. Padding and smoothing absorb tracker jitter. The compare sample shows all three plus the don't, in motion.
14. **Muted-profanity indicator** (`MuteIndicator`): a slashed-speaker tag for exactly the mute window, estimated from the muted character ranges (or exact windows if the pipeline has word timings).
15. **Content advisory card** (`AdvisoryCard`): `advisory` items plus a handling line, derived from whether the case has redactions or mutes.

**Style guide:** `STYLE_GUIDE.md` and `#/style-guide` in the gallery. Do/don't stills are samples under componentId `style-guide` (`src/guide/donts.tsx`, `src/guide/pairs.ts`), rendered to `samples/style-guide/`.
