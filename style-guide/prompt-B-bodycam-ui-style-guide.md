# Kickoff prompt: Bodycam Overlay UI Gallery + Style Guide

Paste everything below the line into a fresh Claude Code session in an empty repo.

---

I run a YouTube channel that publishes narrated police bodycam **case reconstructions**: bodycam, dashcam, 911 audio and CAD logs synced into one story, ending with the court outcome. I want a **component gallery and style guide for on-screen overlays**. It should be a living reference that my editors and my automated render pipeline both use. I'm a software engineer with strong opinions from watching a lot of this genre. For example, a map inset in the corner during a car chase makes a huge difference. Build the gallery so I can react to real rendered examples, not descriptions.

## Tech

- **Remotion** (React → MP4) for the components, so the same code renders in the gallery *and* in production videos.
- A gallery app with one page per component: a live `<Player>` preview, a props panel (Remotion's `zod` schemas + Studio props editing are fine), and a "render sample" script that writes 1080p MP4 + PNG stills into `/samples`.
- Input data for every component is a JSON "case file" fixture (`/fixtures/*.json`): incident metadata, a timeline of events with timestamps, transcript segments, a pursuit route as lat/lng + timestamps, people with roles, charges and outcome. Use invented, clearly fictional data. Don't use real people, real cases or real agency names.
- Maps: MapLibre GL with a free or OSM-based style, or a static-tile approach that renders headlessly in Remotion. Tell me the trade-off before choosing. No API keys committed.

## Components to build (a first pass at each, then I'll iterate)

**Orientation**
1. **Map inset (pursuit)**: corner picture-in-picture with an animated route trail, the current position, the suspect's vehicle vs. units, street labels, auto-zoom, and smooth fade-in/out. Variants: corner mini, half-screen, full-screen "establishing" shot.
2. **Location lower-third**: city, county, state, date, local time. Shown once per scene.
3. **Timeline scrubber / chapter bar**: a thin bar showing the act structure (Call → Contact → Escalation → Arrest → Court), with the current position.
4. **Time-jump marker**: "+4 min later" and similar, so cuts are honest.

**Multi-source**
5. **Split-screen / PiP layouts** for 2–4 synced angles, each with a source badge ("Deputy A, BWC", "Unit 12, Dashcam"), plus an "active angle" highlight.
6. **911 call visualizer**: a waveform + live caption panel shown over a dimmed still, with a caller/dispatcher label.
7. **CAD log ticker**: timestamped dispatch entries typing in.

**Story and context**
8. **Case-file card**: who is involved (roles, not faces), the charges, and "alleged" styling.
9. **Outcome card**: the court disposition and sentence, with a source citation line (court and case number placeholder).
10. **Callout / highlight**: freeze-frame, zoom and a circle or arrow on a detail, with a short label.
11. **Speed / HUD readout** during pursuits: shown only when the data supports it; otherwise an "estimated" style.
12. **Narration captions**: burned-in captions for the narrator vs. dialogue captions for people on scene, visually distinct, with speaker tags.

**Compliance (they have to look intentional, not sloppy)**
13. **Redaction styles**: face/plate/screen blur, pixelation and a solid bar. Compare them side by side, in motion, with tracking jitter.
14. **Muted-profanity indicator**: a subtle visual cue synced to the audio mute.
15. **Content advisory card** for the intro.

## Style guide deliverable

Generate `STYLE_GUIDE.md` plus a rendered `/style-guide` page covering: type scale (choose fonts that are readable over noisy, low-light bodycam footage, and justify them), color tokens (high contrast, colorblind-safe, one accent), safe areas for 16:9 and 9:16 (Shorts crops), motion timing (durations and easing, nothing that fights the footage), a "less is more" rule for how many overlays can be on screen at once, and do/don't stills for each component.

## Process

1. First, propose a short design direction: 3 named visual directions (for example "clinical evidence room", "newsroom", "minimal documentary"), each with a 1-paragraph rationale and a single still mockup rendered from a fixture. Wait for me to choose one.
2. Then build components in the order above, rendering a sample MP4 for each. Stop after every 3 components so I can give notes.
3. Keep `OBSERVATIONS.md`, where I write what I like or dislike from channels I watch. Before each iteration, read it and apply the notes.
4. Don't copy any existing channel's branding, logos, intros or exact layouts. We're designing our own look.
5. Every component must have props that my pipeline can fill from the case-file JSON, because these will be rendered programmatically later.
