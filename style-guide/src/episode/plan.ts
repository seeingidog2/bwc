/**
 * Edit → frame-accurate episode plan (pure; no React). Everything the Episode composition
 * draws is decided here, so it can be checked before a long render:
 *
 * - shot start/length in frames (video time is derived from the shots, never stored);
 * - time jumps between consecutive footage shots (style guide §6: cuts that skip time are
 *   marked), queued with the location lower-third so only one transient shows at a time (§5.2);
 * - act starts in video time for the chapter line, from the case timeline;
 * - narration placement, footage ducking windows, and the draft watermark.
 *
 * Problems are returned, not thrown, so the pipeline can show them all at once; the
 * composition throws on the first error only when asked to render anyway.
 */
import type {Act, CaseFile} from '../schema/casefile';
import type {CardShot, Edit, FootageShot, Narration} from '../schema/edit';
import {ACT_LABELS, type EditPlan} from '../derive';

export const TIMEJUMP_S = 3.5;
export const TIMEJUMP_CARD_S = 4;
export const LOCATION_S = 5;
export const CARD_JUMP_AT_S = 3600; // gaps of an hour or more get the full-screen card variant

export type Transient =
	| {kind: 'timejump'; from: number; to: number; variant: 'inline' | 'card'; note?: string; start: number; frames: number}
	| {kind: 'location'; place?: string; tSec: number; start: number; frames: number};

export type PlannedFootage = FootageShot & {
	start: number; // frame
	frames: number;
	active: string;
	transients: Transient[]; // frames relative to shot start
	narration: PlannedNarration[];
};
export type PlannedCard = CardShot & {start: number; frames: number; narration: PlannedNarration[]};
export type PlannedShot = PlannedFootage | PlannedCard;
export type PlannedNarration = Narration & {start: number; frames: number /* relative to shot */};

export type Issue = {level: 'error' | 'warning'; shotId?: string; message: string};

export type EpisodePlan = {
	fps: number;
	durationInFrames: number;
	shots: PlannedShot[];
	editPlan: EditPlan; // for the chapter line
	drafts: number;
	issues: Issue[];
};

const LAYOUT_COUNT: Record<FootageShot['layout'], [number, number]> = {single: [1, 1], split: [2, 2], pip: [2, 2], grid: [3, 4]};

export const planEpisode = (cf: CaseFile, edit: Edit, opts: {mediaDurations?: Record<string, number>} = {}): EpisodePlan => {
	const fps = edit.fps;
	const issues: Issue[] = [];
	const err = (message: string, shotId?: string) => issues.push({level: 'error', shotId, message});
	const warn = (message: string, shotId?: string) => issues.push({level: 'warning', shotId, message});
	const sources = new Map(cf.sources.map((s) => [s.id, s]));
	const ids = new Set<string>();

	let cursor = 0;
	let prevFootage: FootageShot | null = null;
	const shots: PlannedShot[] = [];
	for (const s of edit.shots) {
		if (ids.has(s.id)) err(`duplicate shot id ${s.id}`, s.id);
		ids.add(s.id);
		if (s.kind === 'card') {
			const frames = Math.max(1, Math.round(s.duration * fps));
			if (s.card === 'advisory' && cf.advisory.length === 0) err('advisory card: the case file has no advisory items', s.id);
			if (s.card === 'outcome' && !cf.outcome) err('outcome card: the case file has no outcome', s.id);
			shots.push({...s, start: cursor, frames, narration: []});
			cursor += frames;
			continue;
		}
		const len = s.out - s.in;
		if (!(len > 0)) err(`out (${s.out}) must be after in (${s.in})`, s.id);
		const frames = Math.max(1, Math.round(len * fps));
		const active = s.active ?? s.sources[0];
		const [lo, hi] = LAYOUT_COUNT[s.layout];
		if (s.sources.length < lo || s.sources.length > hi) err(`layout ${s.layout} needs ${lo === hi ? lo : `${lo}-${hi}`} sources, got ${s.sources.length}`, s.id);
		if (!s.sources.includes(active)) err(`active source ${active} is not shown in the shot`, s.id);
		for (const id of s.sources) {
			const src = sources.get(id);
			if (!src) {
				err(`unknown source ${id}`, s.id);
				continue;
			}
			const dur = opts.mediaDurations?.[id];
			if (dur !== undefined && (s.in < src.offset - 0.05 || s.out > src.offset + dur + 0.05)) {
				err(`${id} has footage for ${src.offset.toFixed(1)}–${(src.offset + dur).toFixed(1)} s only; the shot needs ${s.in.toFixed(1)}–${s.out.toFixed(1)}`, s.id);
			}
			if (s.layout !== 'single' && cf.redactions.some((r) => r.sourceId === id)) err(`${id} has redaction tracks: only single-angle shots can draw them so far (M8)`, s.id);
		}
		const transients: Transient[] = [];
		let tCursor = 0;
		if (prevFootage) {
			const gap = s.in - prevFootage.out;
			if (gap > edit.jumpThreshold) {
				const variant = gap >= CARD_JUMP_AT_S ? 'card' : 'inline';
				const tf = Math.round((variant === 'card' ? TIMEJUMP_CARD_S : TIMEJUMP_S) * fps);
				transients.push({kind: 'timejump', from: prevFootage.out, to: s.in, variant, note: s.jumpNote, start: 0, frames: Math.min(tf, frames)});
				tCursor = tf;
			} else if (gap < -0.05) {
				warn(`goes back ${(-gap).toFixed(1)} s in incident time (a replay or another angle of the same moment); no marker is shown`, s.id);
			}
		}
		if (s.location !== undefined) {
			const lf = Math.round(LOCATION_S * fps);
			if (tCursor + lf <= frames) transients.push({kind: 'location', place: s.location || undefined, tSec: s.in + tCursor / fps, start: tCursor, frames: lf});
			else warn('shot too short for the location lower-third after the time-jump marker; it is skipped', s.id);
		}
		shots.push({...s, start: cursor, frames, active, transients, narration: []});
		cursor += frames;
		prevFootage = s;
	}

	// --- narration ------------------------------------------------------------------------------
	const byId = new Map(shots.map((s) => [s.id, s]));
	let drafts = 0;
	for (const n of edit.narration) {
		const shot = byId.get(n.shotId);
		if (!shot) {
			err(`narration ${n.id}: unknown shot ${n.shotId}`);
			continue;
		}
		if (n.draft) drafts++;
		if (n.audio && n.duration === undefined) err(`narration ${n.id}: audio without duration`, shot.id);
		if (n.author === 'llm' && n.citations.length === 0) err(`narration ${n.id}: LLM-written narration must cite its sources`, shot.id);
		const start = Math.round(n.at * fps);
		const frames = Math.max(1, Math.round((n.duration ?? estimateSpeech(n.text)) * fps));
		if (start + frames > shot.frames) warn(`narration ${n.id} runs ${((start + frames - shot.frames) / fps).toFixed(1)} s past the end of its shot`, shot.id);
		if (!n.audio) warn(`narration ${n.id} is not voiced yet (caption only)`, shot.id);
		shot.narration.push({...n, start, frames});
	}
	for (const s of shots) {
		const ns = [...s.narration].sort((a, b) => a.start - b.start);
		for (let i = 1; i < ns.length; i++) if (ns[i].start < ns[i - 1].start + ns[i - 1].frames) warn(`narration ${ns[i].id} overlaps ${ns[i - 1].id}`, s.id);
		s.narration = ns;
	}

	// --- chapter line: act starts in video time -------------------------------------------------
	const footage = shots.filter((s): s is PlannedFootage => s.kind === 'footage');
	const actStarts: Partial<Record<Act, number>> = {};
	for (const act of Object.keys(ACT_LABELS) as Act[]) {
		const ev = cf.timeline.filter((e) => e.act === act).sort((a, b) => a.t - b.t)[0];
		if (!ev) continue;
		const inside = footage.find((s) => ev.t >= s.in && ev.t < s.out);
		const after = footage.find((s) => s.in >= ev.t);
		const v = inside ? inside.start / fps + (ev.t - inside.in) : after ? after.start / fps : undefined;
		if (v !== undefined) actStarts[act] = Math.round(v * 100) / 100;
	}
	// Chapters must be in order along the video; drop an act that would start before an earlier one.
	let last = -1;
	for (const act of Object.keys(ACT_LABELS) as Act[]) {
		const v = actStarts[act];
		if (v === undefined) continue;
		if (v < last) {
			warn(`act "${act}" would start before the previous act in this cut; left off the chapter line`);
			delete actStarts[act];
		} else last = v;
	}

	return {
		fps,
		durationInFrames: Math.max(1, cursor),
		shots,
		editPlan: {caseId: cf.id, videoDuration: Math.max(1, cursor) / fps, actStarts: actStarts as Record<Act, number>},
		drafts,
		issues,
	};
};

/** ~155 words a minute: a placeholder length for narration that has not been voiced yet. */
export const estimateSpeech = (text: string) => Math.max(1, (text.trim().split(/\s+/).length / 155) * 60);

/** Footage gain at a shot-local frame: `duck` under narration, 0.3 s ramps either side. */
export const duckAt = (frame: number, narration: {start: number; frames: number}[], duck: number, fps: number) => {
	const ramp = 0.3 * fps;
	let g = 1;
	for (const n of narration) {
		const a = n.start - ramp;
		const b = n.start + n.frames + ramp;
		if (frame <= a || frame >= b) continue;
		const k = frame < n.start ? (frame - a) / ramp : frame > n.start + n.frames ? (b - frame) / ramp : 1;
		g = Math.min(g, 1 - (1 - duck) * k);
	}
	return g;
};
