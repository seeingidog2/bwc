/**
 * Episode: a full video from a case file + an edit (cut list). The records pipeline
 * (casefile) exports both; `scripts/render-episode.mjs` renders them.
 *
 * Layers per footage shot, bottom to top: footage (single / MultiAngle), captions + mute
 * tag, chapter line, transients (one at a time: time jump, then location), draft watermark.
 * Card shots replace everything (style guide §5.3). Audio: the active source's (already
 * muted upstream, D20) ducked under narration, plus the narration clips.
 */
import React from 'react';
import {AbsoluteFill, Audio, Sequence, staticFile, useCurrentFrame} from 'remotion';
import {z} from 'zod';
import {CaseFileSchema, type CaseFile} from '../schema/casefile';
import {EditSchema, type Edit} from '../schema/edit';
import {
	advisoryFromCase,
	captionsFromCase,
	caseFileCardFromCase,
	chapterBarFromCase,
	locationFromCase,
	multiAngleFromCase,
	muteFromCase,
	outcomeFromCase,
	redactionFromCase,
	timeJumpFromCase,
} from '../derive';
import {AdvisoryCard} from '../components/AdvisoryCard/AdvisoryCard';
import {CaseFileCard} from '../components/CaseFileCard/CaseFileCard';
import {OutcomeCard} from '../components/OutcomeCard/OutcomeCard';
import {Captions} from '../components/Captions/Captions';
import {MuteIndicator} from '../components/MuteIndicator/MuteIndicator';
import {ChapterBar} from '../components/ChapterBar/ChapterBar';
import {TimeJump} from '../components/TimeJump/TimeJump';
import {LocationLowerThird} from '../components/LocationLowerThird/LocationLowerThird';
import {MultiAngle} from '../components/MultiAngle/MultiAngle';
import {Redaction} from '../components/Redaction/Redaction';
import {Footage} from '../lib/footage';
import {capsStyle, T} from '../theme/tokens';
import {duckAt, planEpisode, type EpisodePlan, type PlannedCard, type PlannedFootage} from './plan';

export const episodeSchema = z.object({
	caseFile: CaseFileSchema,
	edit: EditSchema,
	/** sourceId → media path (relative to `base`), from the bundle's manifest */
	media: z.record(z.string(), z.string()).default({}),
	/** Prefix for media and narration paths: "bundles/<case>/" under /public, or a URL */
	base: z.string().default(''),
	/** Final render: refuse draft narration, unvoiced narration and any plan warning-as-error */
	final: z.boolean().default(false),
});
export type EpisodeProps = z.infer<typeof episodeSchema>;

const join = (base: string, p: string) => (/^(https?:|blob:|data:|\/)/.test(p) ? p : base + p);
const resolve = (p: string) => (/^(https?:|blob:|data:)/.test(p) ? p : staticFile(p));

/** Plan once per props object; throws on errors (and, for a final render, on drafts). */
export const planOrThrow = (p: EpisodeProps): EpisodePlan => {
	const plan = planEpisode(p.caseFile, p.edit);
	const errors = plan.issues.filter((i) => i.level === 'error');
	if (p.final) {
		if (plan.drafts) errors.push({level: 'error', message: `${plan.drafts} narration clips are still drafts: approve them in casefile first`});
		for (const n of p.edit.narration) if (!n.audio) errors.push({level: 'error', message: `narration ${n.id} is not voiced`});
	}
	if (errors.length) throw new Error('Episode cannot render:\n' + errors.map((e) => `- ${e.shotId ? `[${e.shotId}] ` : ''}${e.message}`).join('\n'));
	return plan;
};

const FootageShot: React.FC<{p: EpisodeProps; plan: EpisodePlan; shot: PlannedFootage}> = ({p, plan, shot}) => {
	const cf = p.caseFile;
	const media = Object.fromEntries(Object.entries(p.media).map(([k, v]) => [k, join(p.base, v)]));
	const gain = (f: number) => duckAt(f, shot.narration, p.edit.duck, plan.fps);
	const src = cf.sources.find((s) => s.id === shot.active)!;
	const redacted = cf.redactions.some((r) => r.sourceId === shot.active);

	// Captions: what you hear. Dialogue from the active source, narration lines replace
	// dialogue while they play (footage is ducked under them).
	const narr = shot.narration.map((n) => ({t: shot.in + n.start / plan.fps, end: shot.in + (n.start + n.frames) / plan.fps, text: n.text}));
	const heard = {...cf, transcript: cf.transcript.filter((x) => x.sourceId === shot.active)};
	const dialogue = captionsFromCase(heard, {tStart: shot.in}).segments.filter((s) => !narr.some((n) => s.t < n.end && s.end > n.t));
	const segments = [...dialogue, ...narr.map((n) => ({...n, kind: 'narration' as const, side: 'civilian' as const, muted: []}))];
	const cardJump = shot.transients.find((t) => t.kind === 'timejump' && t.variant === 'card');
	const hold = cardJump ? cardJump.frames : 0;

	return (
		<AbsoluteFill style={{background: '#000'}}>
			{shot.layout === 'single' && redacted ? (
				<>
					{/* Redaction draws the picture (blurred); the sound comes from the same file. */}
					<Redaction {...redactionFromCase(cf, shot.active, {tStart: shot.in, src: media[shot.active], figure: false})} />
					{media[shot.active] ? <Audio src={resolve(media[shot.active])} trimBefore={Math.max(0, Math.round((shot.in - src.offset) * plan.fps))} volume={gain} /> : null}
				</>
			) : shot.layout === 'single' ? (
				<Footage src={media[shot.active]} tStart={shot.in} offset={src.offset} muted={false} volume={gain} />
			) : (
				<MultiAngle
					{...multiAngleFromCase(cf, {sourceIds: shot.sources, tStart: shot.in, layout: shot.layout, active: [{t: shot.in, sourceId: shot.active}], media})}
					gain={gain}
				/>
			)}
			{/* A full-screen time-jump card replaces captions and the chapter line while it shows. */}
			<Sequence from={hold} layout="none" name="captions + chapters">
				{shot.captions ? (
					<>
						<Captions segments={segments} tStart={shot.in + hold / plan.fps} rate={1} hold={0.4} />
						<MuteIndicator {...muteFromCase(cf, {tStart: shot.in + hold / plan.fps, sourceId: shot.active})} />
					</>
				) : null}
				{Object.keys(plan.editPlan.actStarts).length ? <ChapterBar {...chapterBarFromCase(cf, plan.editPlan, {startAt: (shot.start + hold) / plan.fps})} /> : null}
			</Sequence>
			{shot.transients.map((t, i) => (
				<Sequence key={i} from={t.start} durationInFrames={t.frames} layout="none">
					{t.kind === 'timejump' ? (
						<TimeJump {...timeJumpFromCase(cf, t.from, t.to, {variant: t.variant, note: t.note})} />
					) : (
						<LocationLowerThird {...locationFromCase(cf, t.tSec, t.place)} />
					)}
				</Sequence>
			))}
		</AbsoluteFill>
	);
};

const CardShot: React.FC<{cf: CaseFile; shot: PlannedCard}> = ({cf, shot}) => (
	<AbsoluteFill style={{background: T.color.surfaceStrong}}>
		{shot.card === 'advisory' ? <AdvisoryCard {...advisoryFromCase(cf)} /> : null}
		{shot.card === 'casefile' ? <CaseFileCard {...caseFileCardFromCase(cf)} /> : null}
		{shot.card === 'outcome' ? <OutcomeCard {...outcomeFromCase(cf)} /> : null}
	</AbsoluteFill>
);

/** Visible on every frame of a render that contains draft narration (D21). */
const DraftMark: React.FC<{n: number}> = ({n}) => {
	const frame = useCurrentFrame();
	return (
		<div
			style={{
				position: 'absolute',
				top: 10, // above title-safe, clear of the time-jump tag and badges
				left: '50%',
				transform: 'translateX(-50%)',
				padding: '4px 12px',
				border: `2px solid ${T.color.accent}`,
				color: T.color.accent,
				background: 'rgba(0,0,0,0.55)',
				borderRadius: T.radius,
				...capsStyle(-3, 700),
				letterSpacing: '0.14em',
				opacity: frame >= 0 ? 0.9 : 0,
				whiteSpace: 'nowrap',
			}}
		>
			Draft narration ({n}) · not for publication
		</div>
	);
};

export const Episode: React.FC<EpisodeProps> = (raw) => {
	// Input props arrive as plain JSON: apply the schema (defaults, validation) here too.
	const p = React.useMemo(() => episodeSchema.parse(raw), [raw]);
	const plan = React.useMemo(() => planOrThrow(p), [p]);
	return (
		<AbsoluteFill style={{background: '#000'}}>
			{plan.shots.map((shot) => (
				<Sequence key={shot.id} from={shot.start} durationInFrames={shot.frames} name={`${shot.id} (${shot.kind})`}>
					{shot.kind === 'footage' ? <FootageShot p={p} plan={plan} shot={shot} /> : <CardShot cf={p.caseFile} shot={shot} />}
					{shot.narration
						.filter((n) => n.audio)
						.map((n) => (
							<Sequence key={n.id} from={n.start} durationInFrames={n.frames} layout="none" name={`narration ${n.id}`}>
								<Audio src={resolve(join(p.base, n.audio!))} />
							</Sequence>
						))}
				</Sequence>
			))}
			{plan.drafts ? <DraftMark n={plan.drafts} /> : null}
		</AbsoluteFill>
	);
};

/** Composition length and props validation, for Studio and the render script. */
export const calculateEpisodeMetadata = ({props}: {props: unknown}) => {
	const parsed = episodeSchema.safeParse(props);
	if (!parsed.success) throw new Error('Episode props do not match the schema:\n' + parsed.error.issues.slice(0, 10).map((i) => `- ${i.path.join('.')}: ${i.message}`).join('\n'));
	const plan = planOrThrow(parsed.data);
	return {durationInFrames: plan.durationInFrames, fps: plan.fps, width: 1920, height: 1080, props: parsed.data};
};

export type {CaseFile, Edit};
