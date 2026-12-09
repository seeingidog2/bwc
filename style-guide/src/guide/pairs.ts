/** Do/don't pairs for the style guide page and STYLE_GUIDE.md. Paths are relative to /samples. */
export type Pair = {id: string; title: string; do: {img: string; note: string}; dont: {img: string}};

export const PAIRS: Pair[] = [
	{id: 'map-inset', title: '01 Map inset', do: {img: 'map-inset/MapInset-corner.f0200.png', note: '29% wide, top-right at title-safe. Every marker tagged; shape AND color differ; route streets labeled beside the trail.'}, dont: {img: 'style-guide/Dont-map-inset.f0045.png'}},
	{id: 'location-lower-third', title: '02 Location lower-third', do: {img: 'location-lower-third/LocationLowerThird.f0075.png', note: 'Slab with accent rule; city as headline; one mono record line. Once per scene.'}, dont: {img: 'style-guide/Dont-location-lower-third.f0045.png'}},
	{id: 'chapter-bar', title: '03 Chapter bar', do: {img: 'chapter-bar/ChapterBar-transition.f0060.png', note: 'Card on chapter change for 4 s, then a 3px line. Accent only, no siren colors.'}, dont: {img: 'style-guide/Dont-chapter-bar.f0045.png'}},
	{id: 'time-jump', title: '04 Time-jump marker', do: {img: 'time-jump/TimeJump-inline.f0050.png', note: 'Exact, rounded down, with before → after clock.'}, dont: {img: 'style-guide/Dont-time-jump.f0045.png'}},
	{id: 'multi-angle', title: '05 Split / PiP', do: {img: 'multi-angle/MultiAngle-grid4.f0120.png', note: 'Every tile badged; active = outline + inverted badge + audio glyph.'}, dont: {img: 'style-guide/Dont-multi-angle.f0045.png'}},
	{id: 'call-visualizer', title: '06 911 call', do: {img: 'call-visualizer/CallVisualizer.f0420.png', note: 'Speaker by color AND shape AND name; calm level meter; call clock.'}, dont: {img: 'style-guide/Dont-call-visualizer.f0045.png'}},
	{id: 'cad-ticker', title: '07 CAD ticker', do: {img: 'cad-ticker/CadTicker-panel.f0330.png', note: 'Last four entries, newest bright, typing in on the incident clock.'}, dont: {img: 'style-guide/Dont-cad-ticker.f0045.png'}},
	{id: 'case-file-card', title: '08 Case-file card', do: {img: 'case-file-card/CaseFileCard.f0120.png', note: 'Roles not faces; outlined ALLEGED tag; presumption line is part of the card.'}, dont: {img: 'style-guide/Dont-case-file-card.f0045.png'}},
	{id: 'outcome-card', title: '09 Outcome card', do: {img: 'outcome-card/OutcomeCard.f0120.png', note: 'The disposition as recorded, then the sentence, then the source line.'}, dont: {img: 'style-guide/Dont-outcome-card.f0045.png'}},
	{id: 'callout', title: '10 Callout', do: {img: 'callout/Callout-circle.f0090.png', note: 'Freeze is tagged; push in, dim the rest, one circle, a plain label.'}, dont: {img: 'style-guide/Dont-callout.f0045.png'}},
	{id: 'speed-hud', title: '11 Speed HUD', do: {img: 'speed-hud/SpeedHud-estimated.f0120.png', note: 'Measured: solid, exact. Estimated: dashed, ≈, rounded to 5, labeled.'}, dont: {img: 'style-guide/Dont-speed-hud.f0045.png'}},
	{id: 'captions', title: '12 Captions', do: {img: 'captions/Captions-scene.f0210.png', note: 'Slab, speaker tag in side color, muted word as a flat line.'}, dont: {img: 'style-guide/Dont-captions.f0045.png'}},
	{id: 'redaction', title: '13 Redaction', do: {img: 'redaction/Redaction-blur.f0150.png', note: 'Padded 30% and smoothed: nothing slips through when the tracker jitters.'}, dont: {img: 'style-guide/Dont-redaction.f0045.png'}},
	{id: 'mute-indicator', title: '14 Muted profanity', do: {img: 'mute-indicator/MuteIndicator-captions.f0092.png', note: 'Small tag for exactly the mute window, plus the flat line in the caption.'}, dont: {img: 'style-guide/Dont-mute-indicator.f0045.png'}},
	{id: 'advisory-card', title: '15 Advisory card', do: {img: 'advisory-card/AdvisoryCard.f0150.png', note: 'What the video contains and how it is handled, calmly.'}, dont: {img: 'style-guide/Dont-advisory-card.f0045.png'}},
	{id: 'budget', title: 'Overlay budget', do: {img: 'style-guide/Budget-do.f0045.png', note: 'Map + captions + collapsed chapter line: footage still dominates.'}, dont: {img: 'style-guide/Dont-budget.f0045.png'}},
];
