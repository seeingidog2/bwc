import React from 'react';
import {AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {ease, formatLocal, useEnvelope} from '../../lib/motion';
import {calendarDaysBetween, describeGap} from '../../lib/time';

export const timeJumpSchema = z.object({
	/** Incident-clock seconds at the end of the outgoing shot */
	from: z.number(),
	/** Incident-clock seconds at the start of the incoming shot */
	to: z.number(),
	t0: z.string().describe('incident.t0 (ISO with offset)'),
	timezone: z.string(),
	/**
	 * inline: small tag at top-center over the incoming shot (short gaps, same scene).
	 * card: footage dims, big counter rolls up (long gaps, scene changes, court).
	 */
	variant: z.enum(['inline', 'card']).default('inline'),
	/** Optional one-line reason for the cut, e.g. "Deputy waits for backup" */
	note: z.string().optional(),
});
export type TimeJumpProps = z.infer<typeof timeJumpSchema>;

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;

/**
 * Makes cuts honest: says how much incident time was skipped, rounded DOWN,
 * with the exact elapsed and the before → after clock on a mono record line.
 */
export const TimeJump: React.FC<TimeJumpProps> = (p) => {
	const frame = useCurrentFrame();
	const {width, height, fps} = useVideoConfig();
	const safe = safeArea(width, height);
	const portrait = height > width;
	const gap = describeGap(p.to - p.from, p.to - p.from >= 2 * 86400 ? calendarDaysBetween(p.t0, p.from, p.to, p.timezone) : undefined);
	const long = gap.scale === 'days' || gap.scale === 'months';
	const stamp = (t: number) =>
		long
			? formatLocal(p.t0, t, p.timezone, {month: 'short', day: 'numeric', year: 'numeric'})
			: formatLocal(p.t0, t, p.timezone, {hour: 'numeric', minute: '2-digit', second: '2-digit'});
	const zone = long ? '' : ` ${formatLocal(p.t0, p.to, p.timezone, {timeZoneName: 'short'}).split(' ').pop()}`;
	const record = `${stamp(p.from)} → ${stamp(p.to)}${zone}`;

	const env = useEnvelope(0);
	const l1 = useEnvelope(T.motion.staggerFrames);
	const l2 = useEnvelope(T.motion.staggerFrames * 2);
	const l3 = useEnvelope(T.motion.staggerFrames * 3);
	const line = (prog: number): React.CSSProperties => ({opacity: prog, transform: `translateY(${(1 - prog) * 8}px)`});

	if (p.variant === 'inline') {
		return (
			<div
				style={{
					position: 'absolute',
					top: safe.top,
					left: '50%',
					transform: 'translateX(-50%)',
					background: T.color.surface,
					borderTop: `${T.ruleWidth}px solid ${T.color.accent}`,
					borderRadius: T.radius,
					padding: '12px 24px 14px',
					textAlign: 'center',
					opacity: env,
					clipPath: `inset(0 ${interpolate(env, [0, 1], [50, 0])}% 0 ${interpolate(env, [0, 1], [50, 0])}%)`,
					whiteSpace: 'nowrap',
				}}
			>
				<div style={{display: 'flex', alignItems: 'baseline', justifyContent: 'center', gap: 10, ...line(l1)}}>
					<span style={{fontFamily: T.font.display, fontWeight: 700, fontSize: typeSize(portrait ? 1 : 2), color: T.color.ink, fontVariantNumeric: 'tabular-nums'}}>{gap.value}</span>
					<span style={{...capsStyle(portrait ? -1 : 0), color: T.color.ink}}>{gap.unit} later</span>
				</div>
				<div style={{fontFamily: T.font.mono, fontSize: typeSize(-2), color: T.color.inkMuted, marginTop: 4, fontVariantNumeric: 'tabular-nums', ...line(l2)}}>{record}</div>
				{p.note ? <div style={{fontFamily: T.font.body, fontSize: typeSize(-1), color: T.color.inkMuted, marginTop: 6, ...line(l3)}}>{p.note}</div> : null}
			</div>
		);
	}

	// card: dim the footage, roll the counter up to the gap, hold, release
	const roll = interpolate(frame, [4, 4 + Math.round(fps * 0.7)], [0, 1], {...clamp, easing: ease});
	const shown = Math.floor(gap.n * roll);
	const rule = interpolate(frame, [2, 2 + Math.round(fps * 0.7)], [0, 1], {...clamp, easing: ease});
	return (
		<AbsoluteFill style={{background: T.color.scrim, opacity: env, alignItems: 'center', justifyContent: 'center'}}>
			<div style={{textAlign: 'center', padding: `0 ${safe.left}px`}}>
				<div style={{...capsStyle(-1), color: T.color.accent, ...line(l1)}}>Time skipped</div>
				<div style={{display: 'flex', alignItems: 'baseline', justifyContent: 'center', gap: 18, marginTop: 10, ...line(l1)}}>
					<span style={{fontFamily: T.font.display, fontWeight: 700, fontSize: typeSize(portrait ? 6 : 7), lineHeight: 1, color: T.color.ink, fontVariantNumeric: 'tabular-nums'}}>
						+{shown}
					</span>
					<span style={{...capsStyle(portrait ? 2 : 3, 600), color: T.color.ink}}>{gap.unit}</span>
				</div>
				<div style={{height: 2, background: T.color.hairline, margin: '22px auto 18px', width: `${rule * (portrait ? 70 : 40)}%`}} />
				<div style={{fontFamily: T.font.mono, fontSize: typeSize(-1), color: T.color.inkMuted, fontVariantNumeric: 'tabular-nums', ...line(l2)}}>
					{record}
					{long ? null : <span> · {gap.exact} elapsed</span>}
				</div>
				{p.note ? <div style={{fontFamily: T.font.body, fontSize: typeSize(0), color: T.color.ink, marginTop: 14, ...line(l3)}}>{p.note}</div> : null}
			</div>
		</AbsoluteFill>
	);
};
