import React from 'react';
import {interpolate, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {formatLocal, useEnvelope} from '../../lib/motion';

export const locationLowerThirdSchema = z.object({
	city: z.string(),
	county: z.string(),
	state: z.string(),
	stateAbbr: z.string(),
	/** Optional finer place, e.g. "Orchard Rd & Bell Ave" */
	place: z.string().optional(),
	t0: z.string().describe('incident.t0 (ISO with offset)'),
	timezone: z.string(),
	/** Incident-clock second the scene starts at (date/time shown are t0 + tSec, local) */
	tSec: z.number(),
	eyebrow: z.string().default('Location'),
});
export type LocationLowerThirdProps = z.infer<typeof locationLowerThirdSchema>;

/**
 * Shown once per scene, ~4–5 s. City is the headline; county · date · local time
 * is the record line (mono = "from the record"). Time is local to the incident,
 * with zone abbreviation so it's never ambiguous.
 */
export const LocationLowerThird: React.FC<LocationLowerThirdProps> = (p) => {
	const {width, height} = useVideoConfig();
	const safe = safeArea(width, height);
	const portrait = height > width;
	const slab = useEnvelope(0);
	const l1 = useEnvelope(T.motion.staggerFrames);
	const l2 = useEnvelope(T.motion.staggerFrames * 2);
	const l3 = useEnvelope(T.motion.staggerFrames * 3);

	const date = formatLocal(p.t0, p.tSec, p.timezone, {weekday: 'short', month: 'short', day: 'numeric', year: 'numeric'});
	const time = formatLocal(p.t0, p.tSec, p.timezone, {hour: 'numeric', minute: '2-digit', timeZoneName: 'short'});

	const line = (prog: number): React.CSSProperties => ({opacity: prog, transform: `translateX(${(1 - prog) * -12}px)`});

	return (
		<div
			style={{
				position: 'absolute',
				left: safe.left,
				// 16:9: sits above the caption band; 9:16: above Shorts' bottom UI
				bottom: portrait ? safe.bottom + 40 : safe.bottom + 222,
				maxWidth: width - safe.left - safe.right,
				background: T.color.surface,
				borderLeft: `${T.ruleWidth}px solid ${T.color.accent}`,
				borderRadius: T.radius,
				padding: '18px 28px 20px 24px',
				// wipe the slab in from the rule, then stagger the lines
				clipPath: `inset(0 ${interpolate(slab, [0, 1], [100, 0])}% 0 0)`,
				opacity: interpolate(slab, [0, 0.3], [0, 1], {extrapolateRight: 'clamp'}),
			}}
		>
			<div style={{...capsStyle(-2), color: T.color.accent, marginBottom: 6, ...line(l1)}}>{p.eyebrow}</div>
			<div style={{fontFamily: T.font.display, fontSize: typeSize(portrait ? 2 : 3), fontWeight: 600, lineHeight: 1.05, color: T.color.ink, ...line(l2)}}>
				{p.city}, {p.stateAbbr}
			</div>
			{p.place ? (
				<div style={{fontFamily: T.font.body, fontSize: typeSize(0), fontWeight: 500, color: T.color.ink, marginTop: 6, ...line(l2)}}>{p.place}</div>
			) : null}
			<div style={{fontFamily: T.font.mono, fontSize: typeSize(-1), color: T.color.inkMuted, marginTop: 10, fontVariantNumeric: 'tabular-nums', ...line(l3)}}>
				{p.county} · {date} · {time}
			</div>
		</div>
	);
};
