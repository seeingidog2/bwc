import React from 'react';
import {useVideoConfig} from 'remotion';
import {z} from 'zod';
import {RoutePointSchema} from '../../schema/casefile';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {useEnvelope, useIncidentTime} from '../../lib/motion';

export const speedHudSchema = z.object({
	/** Whose speed: "Unit 12", "Silver sedan" */
	label: z.string(),
	kind: z.enum(['suspect', 'unit']),
	points: z.array(RoutePointSchema),
	tStart: z.number(),
	rate: z.number().default(1),
	/** Posted limit for context, if known */
	limitMph: z.number().optional(),
	/** Max seconds between supported samples before the HUD hides (no data = no number) */
	maxGap: z.number().default(60),
	/** under-map: right column under the corner map. corner: bottom-right. */
	position: z.enum(['under-map', 'corner']).default('under-map'),
});
export type SpeedHudProps = z.infer<typeof speedHudSchema>;

const SOURCE: Record<string, string> = {gps: 'GPS', radar: 'Radar', report: 'Per report', estimated: 'Estimated'};

/**
 * Speed only where the record supports it. Measured (GPS/radar): solid, exact
 * integer. Report/estimated: "≈", rounded to 5, dashed outline, the word
 * ESTIMATED. No data around t: the HUD isn't shown at all.
 */
export const SpeedHud: React.FC<SpeedHudProps> = (p) => {
	const {width, height} = useVideoConfig();
	const safe = safeArea(width, height);
	const portrait = height > width;
	const t = useIncidentTime(p.tStart, p.rate);
	const env = useEnvelope(0);

	const pts = p.points.filter((x) => x.speedMph !== undefined).sort((a, b) => a.t - b.t);
	const i = pts.findLastIndex((x) => x.t <= t);
	const a = pts[i];
	const b = pts[i + 1];
	const supported = a && b && b.t - a.t <= p.maxGap;
	const v = supported ? a.speedMph! + (b.speedMph! - a.speedMph!) * ((t - a.t) / (b.t - a.t)) : 0;
	const src = supported ? (a.speedSource === 'gps' || a.speedSource === 'radar') && (b.speedSource === 'gps' || b.speedSource === 'radar') ? a.speedSource! : (b.speedSource === 'estimated' || a.speedSource === 'estimated' ? 'estimated' : 'report') : undefined;
	const measured = src === 'gps' || src === 'radar';
	// fade in/out at the edges of supported data
	const edge = supported ? Math.min(1, (t - a.t) / 1.5 + (i > 0 ? 1 : 0), (pts[pts.length - 1].t - t) / 1.5) : 0;
	const vis = env * Math.max(0, Math.min(1, edge));
	if (vis <= 0) return null;

	const shown = measured ? Math.round(v) : Math.round(v / 5) * 5;
	const color = p.kind === 'suspect' ? T.color.subject : T.color.unit;
	const mapW = Math.round(width * 0.29);
	const pos: React.CSSProperties = portrait
		? {right: safe.right, top: safe.top + Math.round((width - safe.left - safe.right) * 0.62) + 16}
		: p.position === 'under-map'
			? {right: safe.right, top: safe.top + Math.round(mapW * 0.66) + 12}
			: {right: safe.right, bottom: safe.bottom + 230};
	const over = p.limitMph ? shown - p.limitMph : 0;

	return (
		<div
			style={{
				position: 'absolute',
				...pos,
				opacity: vis,
				background: T.color.surface,
				border: measured ? `1px solid ${T.color.hairline}` : `1.5px dashed ${T.color.inkMuted}`,
				borderRadius: T.radius,
				padding: '10px 16px 12px',
				minWidth: 220,
				fontVariantNumeric: 'tabular-nums',
			}}
		>
			<div style={{display: 'flex', justifyContent: 'space-between', gap: 16}}>
				<span style={{...capsStyle(-3), color}}>{p.label}</span>
				<span style={{...capsStyle(-3), color: measured ? T.color.inkMuted : T.color.ink}}>{SOURCE[src!]}</span>
			</div>
			<div style={{display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 2}}>
				<span style={{fontFamily: T.font.mono, fontWeight: 500, fontSize: typeSize(3), color: T.color.ink, lineHeight: 1}}>
					{measured ? '' : '≈'}
					{shown}
				</span>
				<span style={{...capsStyle(-2), color: T.color.inkMuted}}>mph</span>
			</div>
			{p.limitMph ? (
				<div style={{fontFamily: T.font.mono, fontSize: typeSize(-3), color: T.color.inkMuted, marginTop: 6}}>
					posted {p.limitMph}
					{over > 0 ? <span style={{color: T.color.ink}}> · +{over}</span> : null}
				</div>
			) : null}
		</div>
	);
};
