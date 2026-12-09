import React from 'react';
import {interpolate, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {useEnvelope, useIncidentTime} from '../../lib/motion';
import {splitMuted} from '../../lib/transcript';

export const captionSegmentSchema = z.object({
	t: z.number(),
	end: z.number(),
	/** narration: the video's own voice. dialogue: someone on scene. */
	kind: z.enum(['narration', 'dialogue']),
	/** Speaker tag for dialogue, a role ("Deputy A", "Driver") */
	speaker: z.string().optional(),
	side: z.enum(['subject', 'agency', 'civilian']).default('civilian'),
	text: z.string(),
	muted: z.array(z.tuple([z.number(), z.number()])).default([]),
});

export const captionsSchema = z.object({
	segments: z.array(captionSegmentSchema),
	tStart: z.number(),
	rate: z.number().default(1),
	/** Hold a line this long after it ends if nothing follows (s) */
	hold: z.number().default(0.4),
});
export type CaptionsProps = z.infer<typeof captionsSchema>;
type Seg = z.infer<typeof captionSegmentSchema>;

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;
const SIDE = {subject: T.color.subject, agency: T.color.unit, civilian: T.color.ink} as const;

const Text: React.FC<{seg: Seg}> = ({seg}) => (
	<>
		{splitMuted(seg.text, seg.muted).map((r, i) =>
			r.muted ? (
				<span key={i} aria-label="muted" style={{display: 'inline-block', width: `${Math.max(2, r.text.length) * 0.5}em`, height: '0.16em', background: T.color.inkMuted, verticalAlign: '0.28em', margin: '0 0.08em', borderRadius: 1}} />
			) : (
				<span key={i}>{r.text}</span>
			),
		)}
	</>
);

/**
 * Two voices, visibly different:
 * - Dialogue (on scene): left-aligned slab, colored rule + speaker tag
 *   (role, side color AND name), upright text.
 * - Narration (the video's voice): centered, italic, no tag, lighter slab.
 * Muted words are a short flat line at x-height (a "silence"), not asterisks.
 */
export const Captions: React.FC<CaptionsProps> = (p) => {
	const {width, height} = useVideoConfig();
	const safe = safeArea(width, height);
	const portrait = height > width;
	const t = useIncidentTime(p.tStart, p.rate);
	const env = useEnvelope(0);
	const segs = [...p.segments].sort((a, b) => a.t - b.t);
	const cur = segs.find((s) => t >= s.t && t < s.end) ?? segs.find((s, i) => t >= s.end && t < s.end + p.hold && !(segs[i + 1] && segs[i + 1].t <= t));
	if (!cur) return null;
	const fade = Math.min(interpolate(t - cur.t, [0, 0.12], [0, 1], clamp), interpolate(t, [cur.end + p.hold - 0.12, cur.end + p.hold], [1, 0], clamp)) * env;
	const maxW = portrait ? width - safe.left - safe.right : 1300;
	const bottom = portrait ? safe.bottom + 40 : safe.bottom + 56;
	const size = typeSize(portrait ? 1 : 1);

	if (cur.kind === 'narration') {
		return (
			<div style={{position: 'absolute', left: 0, right: 0, bottom, display: 'flex', justifyContent: 'center', opacity: fade}}>
				<div style={{maxWidth: maxW, textAlign: 'center', background: 'rgba(14,15,16,0.62)', padding: '10px 22px 12px', borderRadius: T.radius}}>
					<span style={{fontFamily: T.font.body, fontStyle: 'italic', fontWeight: 400, fontSize: size, lineHeight: 1.3, color: T.color.ink}}>
						<Text seg={cur} />
					</span>
				</div>
			</div>
		);
	}
	const c = SIDE[cur.side];
	return (
		<div style={{position: 'absolute', left: 0, right: 0, bottom, display: 'flex', justifyContent: 'center', opacity: fade}}>
			<div style={{maxWidth: maxW, background: T.color.surface, borderLeft: `${T.ruleWidth}px solid ${c}`, padding: '10px 22px 12px 18px', borderRadius: T.radius}}>
				{cur.speaker ? <div style={{...capsStyle(-3), color: c, marginBottom: 4}}>{cur.speaker}</div> : null}
				<div style={{fontFamily: T.font.body, fontWeight: 500, fontSize: size, lineHeight: 1.3, color: T.color.ink}}>
					<Text seg={cur} />
				</div>
			</div>
		</div>
	);
};
