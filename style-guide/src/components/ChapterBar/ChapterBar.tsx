import React from 'react';
import {interpolate, useCurrentFrame, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {ActSchema} from '../../schema/casefile';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {ease, useEnvelope} from '../../lib/motion';

export const chapterBarSchema = z.object({
	/** Chapters in VIDEO time (seconds from the start of the published video) */
	chapters: z.array(z.object({id: ActSchema, label: z.string(), start: z.number()})).min(1),
	videoDuration: z.number().positive(),
	/** Video time (s) at this component's frame 0, so it can be dropped into any Sequence */
	startAt: z.number().default(0),
	layout: z.enum(['proportional', 'equal']).default('proportional'),
	/**
	 * persistent: labels always visible.
	 * transition: labels + act card expand for `expandSeconds` after each chapter
	 * starts, then collapse to a thin progress line (less on screen most of the time).
	 */
	mode: z.enum(['persistent', 'transition']).default('transition'),
	expandSeconds: z.number().default(4),
});
export type ChapterBarProps = z.infer<typeof chapterBarSchema>;

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;

export const ChapterBar: React.FC<ChapterBarProps> = (p) => {
	const frame = useCurrentFrame();
	const {fps, width, height} = useVideoConfig();
	const safe = safeArea(width, height);
	const portrait = height > width;
	const env = useEnvelope(0);
	const now = p.startAt + frame / fps;

	const chapters = [...p.chapters].sort((a, b) => a.start - b.start);
	const n = chapters.length;
	const idx = Math.max(0, chapters.findLastIndex((c) => c.start <= now));
	const ends = chapters.map((c, i) => (i + 1 < n ? chapters[i + 1].start : p.videoDuration));

	// segment geometry in 0..1
	const segStart = (i: number) => (p.layout === 'equal' ? i / n : chapters[i].start / p.videoDuration);
	const segEnd = (i: number) => (p.layout === 'equal' ? (i + 1) / n : ends[i] / p.videoDuration);
	const within = Math.min(1, Math.max(0, (now - chapters[idx].start) / (ends[idx] - chapters[idx].start)));
	const pos = segStart(idx) + (segEnd(idx) - segStart(idx)) * within;

	// expansion envelope (transition mode)
	const age = now - chapters[idx].start;
	const expanded =
		p.mode === 'persistent'
			? 1
			: Math.min(
					interpolate(age, [0, 0.4], [0, 1], {...clamp, easing: ease}),
					interpolate(age, [p.expandSeconds - 0.5, p.expandSeconds], [1, 0], {...clamp, easing: ease}),
				);

	const barW = width - safe.left - safe.right;
	const labelSize = typeSize(-2);
	const ink = T.color.ink;

	return (
		<div
			style={{
				position: 'absolute',
				left: safe.left,
				width: barW,
				...(portrait ? {top: safe.top - 40} : {bottom: 38}),
				opacity: env,
			}}
		>
			{/* act card, above the current segment */}
			<div
				style={{
					position: 'absolute',
					bottom: 34,
					left: Math.min(segStart(idx) * barW, barW - 360),
					opacity: p.mode === 'transition' ? expanded : 0,
					transform: `translateY(${(1 - expanded) * 8}px)`,
					display: 'flex',
					alignItems: 'baseline',
					gap: 12,
					background: T.color.surface,
					borderLeft: `${T.ruleWidth}px solid ${T.color.accent}`,
					padding: '8px 16px 9px 12px',
					borderRadius: T.radius,
				}}
			>
				<span style={{fontFamily: T.font.mono, fontSize: typeSize(-1), color: T.color.accent, fontVariantNumeric: 'tabular-nums'}}>{String(idx + 1).padStart(2, '0')}</span>
				<span style={{...capsStyle(0, 600), color: ink}}>{chapters[idx].label}</span>
			</div>

			{/* labels row */}
			<div style={{position: 'relative', height: labelSize + 10, opacity: 0.35 + 0.65 * expanded}}>
				{chapters.map((c, i) => {
					const segPx = (segEnd(i) - segStart(i)) * barW;
					const fits = segPx > c.label.length * labelSize * 0.75 + 16;
					if (!fits && i !== idx) return null;
					const isCur = i === idx;
					return (
						<div
							key={c.id + i}
							style={{
								position: 'absolute',
								left: segStart(i) * barW + (i ? 8 : 0),
								bottom: 6,
								...capsStyle(-2, isCur ? 700 : 500),
								color: isCur ? ink : T.color.inkMuted,
								textShadow: '0 0 6px rgba(0,0,0,0.95), 0 0 2px rgba(0,0,0,0.9)',
								whiteSpace: 'nowrap',
								// non-current labels only when expanded (transition mode)
								opacity: isCur ? 1 : expanded,
							}}
						>
							{c.label}
						</div>
					);
				})}
			</div>

			{/* track */}
			<div style={{position: 'relative', height: interpolate(expanded, [0, 1], [3, 4]), background: 'rgba(236,234,227,0.22)', boxShadow: '0 0 6px rgba(0,0,0,0.7)'}}>
				<div style={{position: 'absolute', left: 0, top: 0, bottom: 0, width: `${pos * 100}%`, background: T.color.accent}} />
				{chapters.slice(1).map((c, i) => (
					<div key={c.id + i} style={{position: 'absolute', left: `${segStart(i + 1) * 100}%`, top: -3, width: 2, height: 10, background: ink, opacity: 0.55}} />
				))}
				{/* playhead */}
				<div style={{position: 'absolute', left: `calc(${pos * 100}% - 1px)`, top: -5, width: 3, height: 14, background: ink, boxShadow: '0 0 4px rgba(0,0,0,0.8)'}} />
			</div>
		</div>
	);
};
