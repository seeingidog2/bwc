import React from 'react';
import {interpolate, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {capsStyle, T} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {useIncidentTime} from '../../lib/motion';

export const muteIndicatorSchema = z.object({
	/** Incident-clock windows where the audio is muted */
	windows: z.array(z.object({t: z.number(), end: z.number()})),
	tStart: z.number(),
	rate: z.number().default(1),
	/** Lead/tail (s) so the cue is readable for very short mutes */
	pad: z.number().default(0.25),
	/** caption: above the caption band, right. corner: bottom-right. */
	position: z.enum(['caption', 'corner']).default('caption'),
	label: z.string().default('Muted'),
});
export type MuteIndicatorProps = z.infer<typeof muteIndicatorSchema>;

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;

/** Speaker with a slash. Shared with Captions. */
export const MuteGlyph: React.FC<{size: number; color?: string}> = ({size, color = T.color.ink}) => (
	<svg width={size} height={size} viewBox="0 0 16 16" style={{display: 'block', flex: 'none'}}>
		<path d="M2 6 H5 L9 2.5 V13.5 L5 10 H2 Z" fill={color} />
		<line x1="11" y1="5.5" x2="15" y2="10.5" stroke={color} strokeWidth="1.6" strokeLinecap="round" />
		<line x1="15" y1="5.5" x2="11" y2="10.5" stroke={color} strokeWidth="1.6" strokeLinecap="round" />
	</svg>
);

/** 0..1 level for "is a mute happening now", with soft edges. */
export const muteLevel = (windows: {t: number; end: number}[], t: number, pad = 0.25) =>
	Math.max(0, ...windows.map((w) => Math.min(interpolate(t, [w.t - pad - 0.12, w.t - pad], [0, 1], clamp), interpolate(t, [w.end + pad, w.end + pad + 0.2], [1, 0], clamp))));

/**
 * A subtle, synced cue that audio is muted on purpose (not a glitch): a small
 * slashed-speaker tag that appears for exactly the mute, plus a thin level bar
 * that drops flat. Never a bleep graphic or a big icon.
 */
export const MuteIndicator: React.FC<MuteIndicatorProps> = (p) => {
	const {width, height} = useVideoConfig();
	const safe = safeArea(width, height);
	void width;
	const portrait = height > width;
	const t = useIncidentTime(p.tStart, p.rate);
	const lvl = muteLevel(p.windows, t, p.pad);
	if (lvl <= 0) return null;
	// caption: centered just above the caption band (Captions sits at bottom = safe.bottom + 56 / + 40 portrait)
	const pos: React.CSSProperties =
		p.position === 'corner' ? {right: safe.right, bottom: safe.bottom + 120} : {left: '50%', bottom: safe.bottom + (portrait ? 40 : 56) + 112};
	const center = p.position === 'caption' ? 'translateX(-50%) ' : '';
	return (
		<div style={{position: 'absolute', ...pos, opacity: lvl, transform: `${center}translateY(${(1 - lvl) * 6}px)`, display: 'flex', alignItems: 'center', gap: 8, background: T.color.surface, padding: '6px 11px', borderRadius: T.radius}}>
			<MuteGlyph size={18} />
			<span style={{...capsStyle(-3), color: T.color.ink}}>{p.label}</span>
		</div>
	);
};
