/**
 * Case file (+ edit plan) → component props. These are the functions the render
 * pipeline calls; the gallery uses the same ones on fixtures, so what you see
 * in the gallery is exactly what the pipeline produces.
 */
import {z} from 'zod';
import {ActSchema, type Act, type CaseFile, type Person} from './schema/casefile';
import {muteWindows} from './lib/transcript';
import type {Basemap} from './components/MapInset/basemap';
import type {MapInsetProps} from './components/MapInset/MapInset';
import type {LocationLowerThirdProps} from './components/LocationLowerThird/LocationLowerThird';
import type {ChapterBarProps} from './components/ChapterBar/ChapterBar';
import type {TimeJumpProps} from './components/TimeJump/TimeJump';
import type {MultiAngleProps} from './components/MultiAngle/MultiAngle';
import type {CallVisualizerProps} from './components/CallVisualizer/CallVisualizer';
import type {CadTickerProps} from './components/CadTicker/CadTicker';
import type {CaseFileCardProps} from './components/CaseFileCard/CaseFileCard';
import type {OutcomeCardProps} from './components/OutcomeCard/OutcomeCard';
import type {CalloutProps} from './components/Callout/Callout';
import type {SpeedHudProps} from './components/SpeedHud/SpeedHud';
import type {CaptionsProps} from './components/Captions/Captions';
import type {RedactionProps} from './components/Redaction/Redaction';
import type {MuteIndicatorProps} from './components/MuteIndicator/MuteIndicator';
import type {AdvisoryCardProps} from './components/AdvisoryCard/AdvisoryCard';

export const EditPlanSchema = z.object({
	caseId: z.string(),
	videoDuration: z.number(),
	actStarts: z.record(ActSchema, z.number()),
});
export type EditPlan = z.infer<typeof EditPlanSchema>;

export const ACT_LABELS: Record<Act, string> = {
	call: 'Call',
	contact: 'Contact',
	escalation: 'Escalation',
	arrest: 'Arrest',
	court: 'Court',
};

export const mapInsetFromCase = (
	cf: CaseFile,
	basemap: Basemap,
	opts: Pick<MapInsetProps, 'variant' | 'tStart'> & Partial<MapInsetProps>,
): MapInsetProps => {
	const suspect = cf.route.find((r) => r.kind === 'suspect');
	const pins: MapInsetProps['pins'] = [];
	if (suspect) {
		const first = suspect.points[0];
		const last = suspect.points[suspect.points.length - 1];
		const near = (t: number) => cf.timeline.reduce((a, e) => (Math.abs(e.t - t) < Math.abs(a.t - t) ? e : a));
		pins.push({lat: first.lat, lng: first.lng, label: near(first.t).title, t: first.t});
		pins.push({lat: last.lat, lng: last.lng, label: near(last.t).title, t: last.t});
	}
	return {
		corner: 'tr',
		title: 'Pursuit',
		tracks: cf.route,
		basemap,
		rate: 1,
		clock: {t0: cf.incident.t0, timezone: cf.incident.timezone},
		pins,
		minSpanMeters: 650,
		markerLabels: true,
		...opts,
	};
};

export const locationFromCase = (cf: CaseFile, tSec: number, place?: string): LocationLowerThirdProps => ({
	city: cf.incident.location.city,
	county: cf.incident.location.county,
	state: cf.incident.location.state,
	stateAbbr: cf.incident.location.stateAbbr,
	t0: cf.incident.t0,
	timezone: cf.incident.timezone,
	tSec,
	place,
	eyebrow: 'Location',
});

/** Only acts that actually occur in the case timeline become chapters. */
export const chapterBarFromCase = (cf: CaseFile, edit: EditPlan, opts: Partial<ChapterBarProps> = {}): ChapterBarProps => {
	const present = new Set(cf.timeline.map((e) => e.act));
	const chapters = (Object.keys(ACT_LABELS) as Act[])
		.filter((a) => present.has(a) && edit.actStarts[a] !== undefined)
		.map((a) => ({id: a, label: ACT_LABELS[a], start: edit.actStarts[a]!}));
	return {chapters, videoDuration: edit.videoDuration, startAt: 0, layout: 'proportional', mode: 'transition', expandSeconds: 4, ...opts};
};

/** from/to are incident-clock seconds at the cut (the edit knows both). */
export const timeJumpFromCase = (cf: CaseFile, from: number, to: number, opts: Partial<TimeJumpProps> = {}): TimeJumpProps => ({
	from,
	to,
	t0: cf.incident.t0,
	timezone: cf.incident.timezone,
	variant: to - from >= 3600 ? 'card' : 'inline',
	...opts,
});

/**
 * Angles come from case-file sources; `media` maps sourceId → video file (the
 * pipeline knows where the footage lives). Unmapped sources get a stand-in plate.
 */
export const multiAngleFromCase = (
	cf: CaseFile,
	opts: {sourceIds: string[]; tStart: number; layout?: MultiAngleProps['layout']; active?: MultiAngleProps['active']; media?: Record<string, string>; pipCorner?: MultiAngleProps['pipCorner']},
): MultiAngleProps => ({
	layout: opts.layout ?? (opts.sourceIds.length > 2 ? 'grid' : 'split'),
	angles: opts.sourceIds.map((id) => {
		const s = cf.sources.find((x) => x.id === id);
		if (!s) throw new Error(`multiAngleFromCase: unknown source ${id}`);
		return {sourceId: s.id, badge: s.badge, kind: s.kind, offset: s.offset, ...(opts.media?.[id] ? {src: opts.media[id]} : {})};
	}),
	tStart: opts.tStart,
	active: opts.active ?? [],
	pipCorner: opts.pipCorner ?? 'tr',
});

/** Segments = transcript lines from the 911 source; speaker tags are people[].label (roles). */
export const callFromCase = (cf: CaseFile, opts: {tStart: number; sourceId?: string} & Partial<CallVisualizerProps>): CallVisualizerProps => {
	const {sourceId: sid, ...rest} = opts;
	const src = sid ? cf.sources.find((s) => s.id === sid) : cf.sources.find((s) => s.kind === '911');
	if (!src) throw new Error('callFromCase: case has no 911 source');
	const person = (id: string) => cf.people.find((p) => p.id === id);
	return {
		segments: cf.transcript
			.filter((s) => s.sourceId === src.id)
			.map((s) => {
				const who = person(s.speakerId);
				return {t: s.t, end: s.end, label: who?.label ?? s.speakerId, side: who?.role === 'caller' || who?.role === 'witness' || who?.role === 'victim' ? 'caller' : 'agency', text: s.text, muted: s.muted};
			}),
		callStart: src.offset,
		t0: cf.incident.t0,
		timezone: cf.incident.timezone,
		eyebrow: '911 call',
		captionMode: 'reveal',
		windowSeconds: 8,
		...rest,
	};
};

/**
 * Which side a person is on, for color + shape: subject (amber), agency (blue), civilian (ink).
 * Only suspects are "subject": an uncharged passenger is a civilian.
 */
export const sideOf = (p?: Person): 'subject' | 'agency' | 'civilian' =>
	!p ? 'civilian' : p.role === 'suspect' ? 'subject' : ['deputy', 'officer', 'sergeant', 'dispatcher'].includes(p.role) ? 'agency' : 'civilian';

const fmtDay = (cf: CaseFile) => new Intl.DateTimeFormat('en-US', {timeZone: cf.incident.timezone, month: 'short', day: 'numeric', year: 'numeric'}).format(new Date(cf.incident.t0));

export const cadFromCase = (cf: CaseFile, opts: {tStart: number} & Partial<CadTickerProps>): CadTickerProps => ({
	entries: cf.cad,
	t0: cf.incident.t0,
	timezone: cf.incident.timezone,
	rate: 1,
	variant: 'panel',
	maxLines: 4,
	title: cf.sources.find((s) => s.kind === 'cad')?.badge ?? 'CAD log',
	cps: 45,
	...opts,
});

export const caseFileCardFromCase = (cf: CaseFile): CaseFileCardProps => {
	const shown = cf.people.filter((p) => !['narrator', 'dispatcher', 'caller'].includes(p.role));
	const charged = new Set(cf.charges.map((c) => c.personId));
	return {
		title: cf.incident.title,
		type: cf.incident.type,
		where: `${cf.incident.location.city}, ${cf.incident.location.stateAbbr} · ${fmtDay(cf)}`,
		agency: cf.incident.agency,
		people: shown.map((p) => ({
			label: p.label,
			side: sideOf(p),
			detail: [p.unit, p.age !== undefined && charged.has(p.id) ? `age ${p.age}` : undefined, charged.has(p.id) ? 'charged' : undefined].filter(Boolean).join(' · ') || undefined,
		})),
		charges: cf.charges.map((c) => ({statute: c.statute, description: c.description, degree: c.degree, against: cf.people.find((p) => p.id === c.personId)?.label ?? c.personId})),
		presumption: 'Charges are accusations, not findings of guilt. Every defendant is presumed innocent unless proven guilty in court.',
	};
};

export const outcomeFromCase = (cf: CaseFile, opts: Partial<OutcomeCardProps> = {}): OutcomeCardProps => {
	if (!cf.outcome) throw new Error('outcomeFromCase: case has no outcome');
	const subj = cf.people.find((p) => p.id === cf.charges[0]?.personId);
	return {...cf.outcome, subject: subj?.label, ...opts};
};

export const calloutFromCase = (cf: CaseFile, annotationId: string, opts: {tStart?: number; media?: Record<string, string>} & Partial<CalloutProps> = {}): CalloutProps => {
	const a = cf.annotations.find((x) => x.id === annotationId);
	if (!a) throw new Error(`calloutFromCase: no annotation ${annotationId}`);
	const src = cf.sources.find((s) => s.id === a.sourceId);
	const {media, ...rest} = opts;
	return {annotation: a, tStart: a.t - 0.5, offset: src?.offset ?? 0, zoom: 1.6, freezeTag: 'Frame frozen', ...(media?.[a.sourceId] ? {src: media[a.sourceId]} : {}), ...rest};
};

export const speedFromCase = (cf: CaseFile, trackId: string, opts: {tStart: number} & Partial<SpeedHudProps>): SpeedHudProps => {
	const tr = cf.route.find((r) => r.id === trackId);
	if (!tr) throw new Error(`speedFromCase: no track ${trackId}`);
	return {label: tr.label, kind: tr.kind, points: tr.points, rate: 1, maxGap: 60, position: 'under-map', ...opts};
};

/** On-scene dialogue + narration (911 audio has its own visualizer). */
export const captionsFromCase = (cf: CaseFile, opts: {tStart: number} & Partial<CaptionsProps>): CaptionsProps => ({
	segments: cf.transcript
		.filter((s) => cf.sources.find((x) => x.id === s.sourceId)?.kind !== '911')
		.map((s) => {
			const who = cf.people.find((p) => p.id === s.speakerId);
			const narr = who?.role === 'narrator';
			return {t: s.t, end: s.end, kind: narr ? 'narration' : 'dialogue', speaker: narr ? undefined : who?.label, side: sideOf(who), text: s.text, muted: s.muted};
		}),
	rate: 1,
	hold: 0.4,
	...opts,
});

export const redactionFromCase = (cf: CaseFile, sourceId: string, opts: {tStart: number} & Partial<RedactionProps>): RedactionProps => ({
	regions: cf.redactions.filter((r) => r.sourceId === sourceId),
	style: 'blur',
	offset: cf.sources.find((s) => s.id === sourceId)?.offset ?? 0,
	pad: 0.3,
	smooth: 0.3,
	barLabel: true,
	figure: true,
	...opts,
});

/** Exact windows from `cf.mutes` when the pipeline provided them, else estimated from captions (D19). Pass `sourceId` to keep only the audible source's mutes. */
export const muteFromCase = (cf: CaseFile, {sourceId, ...opts}: {tStart: number; sourceId?: string} & Partial<MuteIndicatorProps>): MuteIndicatorProps => ({
	windows: cf.mutes.length
		? cf.mutes.filter((m) => !sourceId || m.sourceId === sourceId).map(({t, end}) => ({t, end}))
		: muteWindows(sourceId ? cf.transcript.filter((s) => !s.sourceId || s.sourceId === sourceId) : cf.transcript),
	rate: 1,
	pad: 0.25,
	position: 'caption',
	label: 'Muted',
	...opts,
});

export const advisoryFromCase = (cf: CaseFile, opts: Partial<AdvisoryCardProps> = {}): AdvisoryCardProps => ({
	title: 'Viewer advisory',
	items: cf.advisory,
	handling: [cf.redactions.length ? 'Faces of uncharged people and license plates are blurred.' : '', cf.mutes.some((m) => m.kind === 'language') || cf.transcript.some((s) => s.muted.length) ? 'Strong language is muted.' : ''].filter(Boolean).join(' ') || undefined,
	...opts,
});
