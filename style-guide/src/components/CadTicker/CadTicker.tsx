import React from 'react';
import {interpolate, useCurrentFrame, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {formatLocal, useEnvelope, useIncidentTime} from '../../lib/motion';

export const cadTickerSchema = z.object({
	entries: z.array(z.object({t: z.number(), unit: z.string().optional(), code: z.string().optional(), text: z.string()})),
	tStart: z.number(),
	/** Incident seconds per video second (edits often compress dispatch time) */
	rate: z.number().default(1),
	t0: z.string(),
	timezone: z.string(),
	/** panel: last few entries stacked, top-left. line: newest entry only, one strip. */
	variant: z.enum(['panel', 'line']).default('panel'),
	maxLines: z.number().int().min(1).max(8).default(4),
	title: z.string().default('CAD log'),
	/** Typing speed in characters per VIDEO second */
	cps: z.number().default(45),
});
export type CadTickerProps = z.infer<typeof cadTickerSchema>;

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;

/**
 * Dispatch log entries type in as they happen on the incident clock. Mono
 * throughout (it's the record); time in muted, unit + code as a small tag.
 */
export const CadTicker: React.FC<CadTickerProps> = (p) => {
	const frame = useCurrentFrame();
	const {width, height, fps} = useVideoConfig();
	const safe = safeArea(width, height);
	const portrait = height > width;
	const env = useEnvelope(0);
	const t = useIncidentTime(p.tStart, p.rate);
	const shown = [...p.entries].sort((a, b) => a.t - b.t).filter((e) => e.t <= t);
	const visible = shown.slice(p.variant === 'line' ? -1 : -p.maxLines);
	const fmt = (s: number) => formatLocal(p.t0, s, p.timezone, {hour: 'numeric', minute: '2-digit', second: '2-digit'}).replace(/\s?[AP]M$/, '');
	const zone = formatLocal(p.t0, p.tStart, p.timezone, {timeZoneName: 'short'}).split(' ').pop();
	const size = typeSize(portrait ? -2 : -1);
	const blink = Math.floor(frame / 15) % 2 === 0;

	const row = (e: (typeof visible)[number], i: number) => {
		// video seconds since this entry appeared
		const age = (t - e.t) / p.rate;
		const n = Math.floor(age * p.cps);
		const typing = n < e.text.length;
		const isNewest = i === visible.length - 1;
		const enter = interpolate(age * fps, [0, 6], [0, 1], clamp);
		return (
			<div key={`${e.t}-${e.text}`} style={{display: 'grid', gridTemplateColumns: 'auto auto 1fr', columnGap: 14, alignItems: 'baseline', opacity: enter * (isNewest ? 1 : 0.62), padding: '5px 0'}}>
				<span style={{color: T.color.inkMuted}}>{fmt(e.t)}</span>
				<span style={{color: T.color.accent, minWidth: '4ch'}}>{[e.unit, e.code].filter(Boolean).join(' ')}</span>
				<span style={{color: T.color.ink, whiteSpace: p.variant === 'line' ? 'nowrap' : 'normal', overflow: 'hidden'}}>
					{e.text.slice(0, n)}
					{typing || (isNewest && blink) ? <span style={{display: 'inline-block', width: '0.6em', height: '1em', background: T.color.ink, opacity: 0.8, verticalAlign: '-0.15em', marginLeft: 2}} /> : null}
				</span>
			</div>
		);
	};

	if (p.variant === 'line') {
		return (
			<div style={{position: 'absolute', left: safe.left, right: safe.right, top: safe.top, opacity: env}}>
				<div style={{display: 'flex', gap: 18, alignItems: 'baseline', background: T.color.surface, borderLeft: `${T.ruleWidth}px solid ${T.color.accent}`, borderRadius: T.radius, padding: '8px 18px', fontFamily: T.font.mono, fontSize: size}}>
					<span style={{...capsStyle(-3), color: T.color.accent, whiteSpace: 'nowrap'}}>{p.title}</span>
					<div style={{flex: 1, minWidth: 0}}>{visible.map(row)}</div>
				</div>
			</div>
		);
	}
	return (
		<div
			style={{
				position: 'absolute',
				left: safe.left,
				top: safe.top,
				width: portrait ? width - safe.left - safe.right : 760,
				background: T.color.surface,
				borderTop: `${T.ruleWidth}px solid ${T.color.accent}`,
				borderRadius: T.radius,
				padding: '12px 20px 14px',
				opacity: env,
				fontFamily: T.font.mono,
				fontSize: size,
				lineHeight: 1.3,
				fontVariantNumeric: 'tabular-nums',
			}}
		>
			<div style={{display: 'flex', justifyContent: 'space-between', marginBottom: 6}}>
				<span style={{...capsStyle(-3), color: T.color.accent}}>{p.title}</span>
				<span style={{...capsStyle(-3), color: T.color.inkMuted}}>{zone}</span>
			</div>
			{visible.length ? visible.map(row) : <div style={{color: T.color.inkMuted}}>—</div>}
		</div>
	);
};
