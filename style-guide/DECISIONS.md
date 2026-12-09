# Decisions

## D1 · Map rendering for the pursuit inset: **C, our own SVG from a per-case vector extract** (2026-12-07)

| | A. MapLibre GL live in Remotion | B. Pre-fetched raster tiles | C. Per-case vector extract → our own SVG (**chosen**) |
|---|---|---|---|
| How | WebGL map in headless Chrome (`--gl=angle`), `delayRender` until tiles are idle each frame. Free key-less vector tiles (e.g. OpenFreeMap). | Fetch tiles for the route bbox once, stitch into one large image, animate pan/zoom. | `scripts/fetch-basemap` pulls roads, water and street names for the route bbox once (Overpass API or a Protomaps PMTiles extract; free, no key, ODbL attribution), saves GeoJSON next to the case file. The component projects it (Web Mercator) and draws SVG. |
| Look | Real cartography, smooth zoom, 3D tilt possible. Styling via a style JSON. | Locked to the provider's style. Labels blur when zoomed. | Fully on-brand: our palette and type, only the streets that matter, labeled exactly how we want. |
| Render speed / determinism | Slowest. Every frame waits on tiles, it needs network at render time, and output changes if the tile host changes. GPU flags in CI. | Fast, deterministic. | Fast, deterministic, offline after the one fetch. |
| Risks | Flaky frames (missing tiles), tile-host usage limits on bulk automated renders. | OSM's own tile servers forbid bulk/offline scraping, so you need a provider that permits it. | We own cartography (label placement/collision, simplification). No satellite imagery. |

**Chosen: C** for the corner-mini and half-screen variants, where the inset is small, stylized and on screen for minutes per video. **A is not built.** It stays possible as an opt-in for the full-screen establishing shot if you want 3D tilt and building footprints there (`Config.setChromiumOpenGlRenderer('angle')` is already set). For now the `full` variant uses C too. Fixtures use a *synthetic* street grid, so no fictional incident is drawn on a real town's streets.

Implementation notes for D1:
- `scripts/fetch-basemap.mjs <case.json> <out.basemap.json>`: Overpass query for the padded route bbox (widened to ≥16:9), drops driveways and parking aisles, joins same-named OSM ways, and backs off exponentially on 429/5xx (the public server is often at capacity). Refuses cases marked `fictional`. Tested against real OSM data (889 features for a 2.4 × 1.7 km box) and rendered through all variants.
- `scripts/gen-synthetic-basemap.mjs`: the fictional town for fixtures.
- The camera is a pure function of incident time (windowed average of the focus track), so there's no per-frame state, re-renders are identical, and zoom never snaps.

## D2 · Gallery: Vite + `@remotion/player`, and Remotion Studio too

`npm run gallery` serves one page per component: a live `<Player>` per sample, a props panel generated from the zod schema (enums become selects, numbers/booleans/strings get inputs, nested data is JSON), links to the rendered MP4 and stills, and `#/style-guide` (tokens, WCAG contrast over worst-case footage, type scale, motion, safe areas). Large fixture blobs (basemap, tracks) stay out of the editor. Studio (`npm run studio`) shows the same samples via the same registry. `src/samples.json` holds sample metadata (ids, durations, still frames) so the Node render script and the TSX registry share one list.

## D3 · Time model

Case-file times are seconds on the incident clock, relative to `incident.t0` (ISO with offset). Each source has an `offset` (from audio sync in the records pipeline). Wall-clock strings are always derived and never stored, so a corrected `t0` fixes every overlay at once.

## D4 · One theme: Evidence Room (chosen 2026-12-07)

Components read only from `T` in `src/theme/tokens.ts`. The other two directions were deleted. Their stills stay in `samples/directions/` for reference.

## D5 · zod v4

Remotion 4.0.548 depends on zod 4, so the project pins `zod@4.6.7` to share one instance with `@remotion/zod-types` (Studio's props editor needs this).

## D6 · Large MP4s not committed

`samples/**/*.mp4` is gitignored. PNG stills are committed so do/don't references diff in review. Flip this if you want MP4s in git (or use LFS).

## D7 · `fictional` is a boolean, not `literal(true)`

The first schema required `fictional: true`, which would have rejected every real case file. Fixtures set it to `true`, and real-data tools refuse fictional cases.

## D8 · Case file vs. edit plan

The case file describes the *incident* (incident-clock times). Where things land in the *video* (chapter starts, video duration) comes from an edit plan (`fixtures/case-0417-edit.json`, `EditPlanSchema` in `src/derive.ts`) that the edit/pipeline produces. Components never mix the two clocks: the map takes `tStart` + `rate` (incident seconds per video second), and the chapter bar takes video seconds.

## D9 · `src/derive.ts` is the pipeline contract

`mapInsetFromCase`, `locationFromCase` and `chapterBarFromCase` turn a case file (+ basemap / edit plan) into component props. The gallery samples are built with these same functions, so the gallery shows exactly what the pipeline will produce. `render-sample.mjs --props=file.json <sampleId>` merges a props file over a sample's defaults for programmatic renders.

## D10 · Sample MP4s at CRF 26

The stand-in plate's per-frame grain made CRF 18 review copies ~80 Mbps (617 MB for 8 clips). At CRF 26 they total ~45 MB and overlay text stays crisp. The grain gets smoothed, which doesn't matter for judging overlays. Use `--crf=18` for a high-quality render.

## D11 · Gallery is a Vite app; no React plugin

`@vitejs/plugin-react`'s current release has a Babel peer conflict with Remotion's dependency tree. Vite 8's built-in TSX transform is enough (we lose fast-refresh; a full reload is fine for a gallery).

## D12 · Overlays may cover the device burn-in (2026-12-07, your note)

The corner map sits top-right at title-safe and covers the device's timestamp/serial burn-in. The burn-in is no longer a reserved zone (`burnInZone` was removed from `src/theme/safe.ts`). Our overlays carry incident-local time wherever time matters, so the viewer doesn't lose the clock.

## D13 · Time jumps round down

"+4 min later" for a 4:50 gap: the label never claims more time passed than did. The exact elapsed time and the before → after clock sit on the record line, so nothing is hidden. Multi-day gaps use local calendar days (Mar 14 → Jun 12 = "+90 days").

## D14 · Multi-angle: tiles hold position; footage via `src`

The active angle is shown by an outline, an inverted badge and an audio glyph, never by moving tiles, so viewers keep track of which camera is where. PiP is the exception: the active angle goes full-frame, a cut like any edit. The PiP inset defaults to top-right (over the burn-in, D12), and the full-frame angle's badge takes top-left. The pipeline passes `media: {sourceId: url}` to `multiAngleFromCase`; each tile trims its video by `sources[].offset`. Tested with real MP4s served over HTTP.

## D15 · 911 waveform from real audio when available

`audioSrc` → `@remotion/media-utils` `getWaveformPortion` over a rolling 8 s window. Without it, the level is synthesized deterministically from transcript timing, so fixtures still look right. Bars are colored by who is speaking at that instant (from transcript segments), not by audio analysis. Tested with a generated WAV served over HTTP; remote audio needs CORS headers.

## D16 · Case-file additions: `annotations` and `redactions`

Callouts need a frame and a point. Redaction needs tracked boxes. Both come from upstream (an editor's pick, a face/plate tracker), so they live in the case file and stay fillable by the pipeline: `annotations[]` (t, sourceId, normalized x/y/r, shape, label) and `redactions[]` (sourceId, kind, optional style, normalized boxes on the incident clock). Fixture tracks are generated by `scripts/gen-fixture-tracks.mjs`, which follows the stand-in plate's drift and adds tracker noise.

## D17 · Sides: only charged suspects are amber

`sideOf()` in `derive.ts` maps roles to subject / agency / civilian. An uncharged passenger is a civilian (ink). Amber is reserved for the person the case is about, so color never implies guilt by association.

## D18 · Do/don't stills are rendered, not drawn

Each "don't" is rendered either from our component with bad inputs (an estimated speed marked GPS, a redaction with no padding, six overlays at once) or as a small mock of a common habit (siren colors, "moments later", BLEEP stamps). They're samples under componentId `style-guide`, so they re-render whenever the components change.

## D19 · Mute timing is estimated from character ranges

The case file records muted *character* ranges. `muteWindows()` converts them to time assuming a uniform speaking rate across the segment. That's close enough for a ±0.25 s padded cue, but if the records pipeline has word timings, pass exact windows to `MuteIndicator`.

## D20 · The records pipeline hands over exact mutes and pre-muted media

`casefile export` (the records pipeline) writes a bundle: `case.json`, `media/<sourceId>.mp4|.m4a` and `manifest.json`. The footage in it already has every human-confirmed mute applied as silence with a 20 ms fade, so uncensored audio never reaches a render. The case file gains `mutes[]`: exact incident-clock windows per source, from word timings, with kind `language` or `pii`. `muteFromCase` uses them when present (filtered to the audible source if given) and falls back to the D19 estimate otherwise. Captions keep `muted` character ranges for the flat-line treatment; names and other PII are replaced in the text by placeholders such as `[name]` before export, so they never appear in the case file.

The zod schema stays the single source of truth. `npm run schema` writes `fixtures/casefile.schema.json` (input shape: defaulted fields are optional); casefile vendors that file, validates every export against it, and has a test that fails when its copy drifts. `npm run validate-case <file>` parses a case file with the real zod schema and checks its cross-references (speakers, sources, mute ranges).

Edits happen entirely here (no FCPXML/NLE round trip); the cut list arrives from casefile in the next step as an extended edit plan.

## D21 · Episodes are rendered from an edit list, and drafts cannot be published

`Episode` takes a casefile bundle: `case.json` (CaseFile), `edit.json` (EditSchema:
ordered footage/card shots on the incident clock, narration blocks) and media paths. All
timing is derived by `planEpisode`, which also checks layouts, coverage and citations.
Narration ducks dialogue to `duck` (0.25) and replaces dialogue captions while it plays.
Any draft narration puts a "Draft narration (n) · not for publication" mark on every frame;
`final` mode refuses to render with drafts or unvoiced narration. `render-episode.mjs`
deletes Remotion's temp bundle on exit because it copies all of `public/`.

## D22 · Redaction is burned in upstream

casefile blurs faces and plates into the mezzanine it hands over (its M8), so bundles from
casefile carry `redactions: []` and the footage is already safe in every layout. The
`Redaction` component remains for samples and for footage that did not come through casefile.
