/**
 * Every renderable sample: drives Studio compositions, the gallery app and
 * scripts/render-sample.mjs. Add a component = add entries here.
 */
import React from 'react';
import {AbsoluteFill} from 'remotion';
import {z} from 'zod';
import {BodycamPlate} from './plates/BodycamPlate';
import {FIXTURES} from './fixtures';
import SAMPLE_META from './samples.json';
import {
	advisoryFromCase,
	cadFromCase,
	callFromCase,
	calloutFromCase,
	captionsFromCase,
	caseFileCardFromCase,
	chapterBarFromCase,
	locationFromCase,
	mapInsetFromCase,
	multiAngleFromCase,
	muteFromCase,
	outcomeFromCase,
	redactionFromCase,
	speedFromCase,
	timeJumpFromCase,
} from './derive';
import {CadTicker, cadTickerSchema} from './components/CadTicker/CadTicker';
import {CaseFileCard, caseFileCardSchema} from './components/CaseFileCard/CaseFileCard';
import {OutcomeCard, outcomeCardSchema} from './components/OutcomeCard/OutcomeCard';
import {Callout, calloutSchema} from './components/Callout/Callout';
import {SpeedHud, speedHudSchema} from './components/SpeedHud/SpeedHud';
import {Captions, captionsSchema} from './components/Captions/Captions';
import {Redaction, redactionSchema} from './components/Redaction/Redaction';
import {RedactionCompare, redactionCompareSchema} from './components/Redaction/RedactionCompare';
import {AdvisoryCard, advisoryCardSchema} from './components/AdvisoryCard/AdvisoryCard';
import {BudgetDo, DONTS} from './guide/donts';
import {CaptionsWithMute, captionsWithMuteSchema, MapWithHud, mapWithHudSchema} from './composites';
import {TimeJump, timeJumpSchema} from './components/TimeJump/TimeJump';
import {MultiAngle, multiAngleSchema} from './components/MultiAngle/MultiAngle';
import {CallVisualizer, callVisualizerSchema} from './components/CallVisualizer/CallVisualizer';
import {MapInset, mapInsetSchema} from './components/MapInset/MapInset';
import {LocationLowerThird, locationLowerThirdSchema} from './components/LocationLowerThird/LocationLowerThird';
import {ChapterBar, chapterBarSchema} from './components/ChapterBar/ChapterBar';

export type Background = 'plate' | 'plate-left' | 'none';

export type SampleMeta = {
	id: string;
	componentId: string;
	title: string;
	durationInFrames: number;
	width?: number;
	height?: number;
	background: Background;
	/** frames exported as PNG stills by render-sample */
	stills: number[];
};
export type Sample = SampleMeta & {component: React.FC<any>; schema: z.ZodTypeAny; props: Record<string, unknown>};

export type ComponentDoc = {id: string; number: number; title: string; group: string; summary: string};

export const COMPONENTS: ComponentDoc[] = [
	{id: 'map-inset', number: 1, group: 'Orientation', title: 'Map inset (pursuit)', summary: 'Animated route trail, current positions, street labels, auto-zoom. Variants: corner, half, full establishing.'},
	{id: 'location-lower-third', number: 2, group: 'Orientation', title: 'Location lower-third', summary: 'City, county, state, date, local time. Once per scene.'},
	{id: 'chapter-bar', number: 3, group: 'Orientation', title: 'Timeline / chapter bar', summary: 'Act structure with current position; expands on chapter change, otherwise a thin line.'},
	{id: 'time-jump', number: 4, group: 'Orientation', title: 'Time-jump marker', summary: 'Honest cuts: "+4 min later", rounded down, with the exact before → after clock. Inline tag or full card.'},
	{id: 'multi-angle', number: 5, group: 'Multi-source', title: 'Split-screen / PiP layouts', summary: '2–4 synced angles with source badges; the active angle (whose audio you hear) is outlined.'},
	{id: 'cad-ticker', number: 7, group: 'Multi-source', title: 'CAD log ticker', summary: 'Dispatch entries type in on the incident clock: time, unit + code, text. Panel or one-line strip.'},
	{id: 'case-file-card', number: 8, group: 'Story and context', title: 'Case-file card', summary: 'Who is involved (roles, shape + color by side) and the charges, tagged ALLEGED, with the presumption line.'},
	{id: 'outcome-card', number: 9, group: 'Story and context', title: 'Outcome card', summary: 'Disposition, sentence and a source line (court, case number, date).'},
	{id: 'callout', number: 10, group: 'Story and context', title: 'Callout / highlight', summary: 'Freeze (tagged), push in, dim the rest, circle/arrow/box, short label.'},
	{id: 'speed-hud', number: 11, group: 'Story and context', title: 'Speed HUD', summary: 'Measured speeds solid and exact; estimates dashed, "≈", rounded to 5; hidden without data.'},
	{id: 'captions', number: 12, group: 'Story and context', title: 'Narration + dialogue captions', summary: 'Dialogue: slab, side-colored rule and speaker tag. Narration: centered italic, no tag.'},
	{id: 'redaction', number: 13, group: 'Compliance', title: 'Redaction styles', summary: 'Blur, pixelate, solid bar on tracked faces/plates; padded and smoothed against tracker jitter.'},
	{id: 'mute-indicator', number: 14, group: 'Compliance', title: 'Muted-profanity indicator', summary: 'Slashed-speaker tag for exactly the mute window, plus a flat line in the caption.'},
	{id: 'advisory-card', number: 15, group: 'Compliance', title: 'Content advisory card', summary: 'Intro card: what the video contains and how sensitive material is handled.'},
	{id: 'call-visualizer', number: 6, group: 'Multi-source', title: '911 call visualizer', summary: 'Rolling level meter colored by speaker, live caption with speaker tag, call clock, over a dimmed still.'},
];

const {caseFile: cf, basemap, edit} = FIXTURES.pursuit;

// Active-angle edits (incident clock): who we hear, and therefore who is outlined
const ANGLES_STOP = [
	{t: 289, sourceId: 'dash-12'},
	{t: 290, sourceId: 'bwc-a'},
	{t: 297.5, sourceId: 'dash-12'},
];
const ANGLES_ARREST = [
	{t: 586, sourceId: 'dash-12'},
	{t: 589.5, sourceId: 'bwc-b'},
	{t: 593.5, sourceId: 'bwc-a'},
];

// Component + props per sample id; titles/durations/stills come from samples.json
const IMPL: Record<string, Pick<Sample, 'component' | 'schema' | 'props'>> = {
	'MapInset-corner': {component: MapInset, schema: mapInsetSchema, props: mapInsetFromCase(cf, basemap, {variant: 'corner', tStart: 418})},
	'MapInset-half': {component: MapInset, schema: mapInsetSchema, props: mapInsetFromCase(cf, basemap, {variant: 'half', tStart: 488})},
	'MapInset-full': {component: MapInset, schema: mapInsetSchema, props: mapInsetFromCase(cf, basemap, {variant: 'full', tStart: 300, rate: 20, title: 'The pursuit'})},
	'MapInset-shorts': {component: MapInset, schema: mapInsetSchema, props: mapInsetFromCase(cf, basemap, {variant: 'corner', corner: 'tl', tStart: 418})},
	LocationLowerThird: {component: LocationLowerThird, schema: locationLowerThirdSchema, props: locationFromCase(cf, 214, 'Orchard Rd & Bell Ave')},
	'LocationLowerThird-shorts': {component: LocationLowerThird, schema: locationLowerThirdSchema, props: locationFromCase(cf, 214, 'Orchard Rd & Bell Ave')},
	'ChapterBar-transition': {component: ChapterBar, schema: chapterBarSchema, props: chapterBarFromCase(cf, edit, {startAt: 379})},
	'ChapterBar-persistent': {component: ChapterBar, schema: chapterBarSchema, props: chapterBarFromCase(cf, edit, {startAt: 620, mode: 'persistent', layout: 'equal'})},
	'TimeJump-inline': {component: TimeJump, schema: timeJumpSchema, props: timeJumpFromCase(cf, 228, 290, {note: 'Deputy A runs the plate and returns'})},
	'TimeJump-card': {component: TimeJump, schema: timeJumpSchema, props: timeJumpFromCase(cf, 600, 7776000)},
	'TimeJump-shorts': {component: TimeJump, schema: timeJumpSchema, props: timeJumpFromCase(cf, 228, 290)},
	'MultiAngle-split': {
		component: MultiAngle,
		schema: multiAngleSchema,
		props: multiAngleFromCase(cf, {sourceIds: ['bwc-a', 'dash-12'], tStart: 289, active: ANGLES_STOP}),
	},
	'MultiAngle-pip': {
		component: MultiAngle,
		schema: multiAngleSchema,
		props: multiAngleFromCase(cf, {sourceIds: ['bwc-a', 'dash-12'], tStart: 289, layout: 'pip', active: ANGLES_STOP}),
	},
	'MultiAngle-grid3': {
		component: MultiAngle,
		schema: multiAngleSchema,
		props: multiAngleFromCase(cf, {sourceIds: ['dash-12', 'bwc-a', 'bwc-b'], tStart: 586, active: ANGLES_ARREST}),
	},
	'MultiAngle-grid4': {
		component: MultiAngle,
		schema: multiAngleSchema,
		props: multiAngleFromCase(cf, {sourceIds: ['bwc-a', 'bwc-b', 'dash-12', 'dash-7'], tStart: 586, active: ANGLES_ARREST}),
	},
	'MultiAngle-shorts': {
		component: MultiAngle,
		schema: multiAngleSchema,
		props: multiAngleFromCase(cf, {sourceIds: ['dash-12', 'bwc-a', 'bwc-b'], tStart: 586, active: ANGLES_ARREST}),
	},
	CallVisualizer: {component: CallVisualizer, schema: callVisualizerSchema, props: callFromCase(cf, {tStart: -56})},
	'CadTicker-panel': {component: CadTicker, schema: cadTickerSchema, props: cadFromCase(cf, {tStart: 190, rate: 14})},
	'CadTicker-line': {component: CadTicker, schema: cadTickerSchema, props: cadFromCase(cf, {tStart: 300, rate: 3, variant: 'line'})},
	'CadTicker-shorts': {component: CadTicker, schema: cadTickerSchema, props: cadFromCase(cf, {tStart: 190, rate: 14, maxLines: 3})},
	CaseFileCard: {component: CaseFileCard, schema: caseFileCardSchema, props: caseFileCardFromCase(cf)},
	'CaseFileCard-shorts': {component: CaseFileCard, schema: caseFileCardSchema, props: caseFileCardFromCase(cf)},
	OutcomeCard: {component: OutcomeCard, schema: outcomeCardSchema, props: outcomeFromCase(cf)},
	'OutcomeCard-pending': {component: OutcomeCard, schema: outcomeCardSchema, props: outcomeFromCase(cf, {status: 'pending', disposition: 'Awaiting trial on all three charges', sentence: undefined, date: undefined})},
	'OutcomeCard-shorts': {component: OutcomeCard, schema: outcomeCardSchema, props: outcomeFromCase(cf)},
	'Callout-circle': {component: Callout, schema: calloutSchema, props: calloutFromCase(cf, 'brake-lights')},
	'Callout-arrow': {component: Callout, schema: calloutSchema, props: calloutFromCase(cf, 'brake-lights', {annotation: {...cf.annotations[0], shape: 'arrow'}})},
	'SpeedHud-gps': {
		component: MapWithHud,
		schema: mapWithHudSchema,
		props: {map: mapInsetFromCase(cf, basemap, {variant: 'corner', tStart: 486}), hud: [speedFromCase(cf, 'u12', {tStart: 486, limitMph: 45})]},
	},
	'SpeedHud-estimated': {
		component: MapWithHud,
		schema: mapWithHudSchema,
		props: {map: mapInsetFromCase(cf, basemap, {variant: 'corner', tStart: 486}), hud: [speedFromCase(cf, 'u12', {tStart: 486}), speedFromCase(cf, 'suspect', {tStart: 486})]},
	},
	'SpeedHud-solo': {component: SpeedHud, schema: speedHudSchema, props: speedFromCase(cf, 'suspect', {tStart: 520, position: 'corner'})},
	'Captions-scene': {component: Captions, schema: captionsSchema, props: captionsFromCase(cf, {tStart: 288.5})},
	'Captions-shorts': {component: Captions, schema: captionsSchema, props: captionsFromCase(cf, {tStart: 288.5})},
	'Redaction-compare': {component: RedactionCompare, schema: redactionCompareSchema, props: redactionFromCase(cf, 'bwc-a', {tStart: 225})},
	'Redaction-blur': {component: Redaction, schema: redactionSchema, props: redactionFromCase(cf, 'bwc-a', {tStart: 225})},
	'MuteIndicator-captions': {
		component: CaptionsWithMute,
		schema: captionsWithMuteSchema,
		props: {captions: captionsFromCase(cf, {tStart: 293}), mute: muteFromCase(cf, {tStart: 293})},
	},
	AdvisoryCard: {component: AdvisoryCard, schema: advisoryCardSchema, props: advisoryFromCase(cf)},
	'AdvisoryCard-shorts': {component: AdvisoryCard, schema: advisoryCardSchema, props: advisoryFromCase(cf)},
	'CallVisualizer-shorts': {component: CallVisualizer, schema: callVisualizerSchema, props: callFromCase(cf, {tStart: -27})},
};

// Style-guide stills (do/don't). Not components: rendered to samples/style-guide/.
const EMPTY = z.object({});
for (const [k, d] of Object.entries(DONTS)) IMPL[`Dont-${k}`] = {component: d.C, schema: EMPTY, props: {}};
IMPL['Budget-do'] = {component: BudgetDo, schema: EMPTY, props: {}};

export const SAMPLES: Sample[] = (SAMPLE_META as SampleMeta[]).map((m) => {
	const impl = IMPL[m.id];
	if (!impl) throw new Error(`samples.json lists ${m.id} but registry.tsx has no implementation`);
	return {...m, ...impl};
});

/** Wraps a component over a stand-in footage plate so legibility is judged honestly. */
export const withBackground = (C: React.FC<any>, bg: Background): React.FC<any> => {
	const Wrapped: React.FC<any> = (props) => (
		<AbsoluteFill>
			{bg === 'plate' ? <BodycamPlate /> : null}
			{bg === 'plate-left' ? (
				<AbsoluteFill style={{width: '50%', overflow: 'hidden'}}>
					<AbsoluteFill style={{width: '200%', left: '-50%'}}>
						<BodycamPlate burnIn={false} />
					</AbsoluteFill>
				</AbsoluteFill>
			) : null}
			{bg === 'none' ? <AbsoluteFill style={{background: '#000'}} /> : null}
			<C {...props} />
		</AbsoluteFill>
	);
	Wrapped.displayName = `WithBg(${C.displayName ?? C.name})`;
	return Wrapped;
};
