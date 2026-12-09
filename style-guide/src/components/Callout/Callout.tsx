import React from 'react';
import {AbsoluteFill, Freeze, interpolate, useCurrentFrame, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {AnnotationSchema} from '../../schema/casefile';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {ease, useEnvelope} from '../../lib/motion';
import {Footage} from '../../lib/footage';

export const calloutSchema = z.object({
	annotation: AnnotationSchema,
	/** Incident-clock second at frame 0 (the freeze happens when the clock reaches annotation.t) */
	tStart: z.number(),
	/** Source video/image for annotation.sourceId; omit for the stand-in plate */
	src: z.string().optional(),
	offset: z.number().default(0),
	/** Max zoom toward the detail */
	zoom: z.number().min(1).max(3).default(1.6),
	/** Tag the frozen frame so viewers know the footage stopped */
	freezeTag: z.string().default('Frame frozen'),
});
export type CalloutProps = z.infer<typeof calloutSchema>;

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;

/**
 * Freeze → push in toward the detail (and halfway to center) → dim the rest →
 * draw the circle/arrow/box → label. The footage is visibly frozen (tag),
 * because a freeze changes what the viewer is seeing.
 */
export const Callout: React.FC<CalloutProps> = (p) => {
	const frame = useCurrentFrame();
	const {width: W, height: H, fps, durationInFrames} = useVideoConfig();
	const safe = safeArea(W, H);
	const a = p.annotation;
	const freezeAt = Math.max(0, Math.round((a.t - p.tStart) * fps));
	const since = frame - freezeAt;
	const out = interpolate(frame, [durationInFrames - 12, durationInFrames], [1, 0], clamp);
	const push = interpolate(since, [0, 22], [0, 1], {...clamp, easing: ease}) * out;
	const draw = interpolate(since, [12, 26], [0, 1], {...clamp, easing: ease}) * out;
	const tagIn = useEnvelope(freezeAt);

	// zoom about the target, while panning it halfway to the frame center
	const s = 1 + (p.zoom - 1) * push;
	const tx = a.x * W;
	const ty = a.y * H;
	const sx = tx + (W / 2 - tx) * 0.5 * push;
	const sy = ty + (H / 2 - ty) * 0.5 * push;
	const r = a.r * W * s;

	const footage = <Footage src={p.src} tStart={p.tStart} offset={p.offset} />;
	const labelLeft = sx < W * 0.55;
	const lx = labelLeft ? sx + r + 70 : sx - r - 70;
	const circ = 2 * Math.PI * r;

	return (
		<AbsoluteFill>
			<AbsoluteFill style={{transformOrigin: `${tx}px ${ty}px`, transform: `translate(${sx - tx}px, ${sy - ty}px) scale(${s})`}}>
				{since >= 0 ? <Freeze frame={freezeAt}>{footage}</Freeze> : footage}
			</AbsoluteFill>
			{/* dim everything but the detail */}
			<svg width={W} height={H} style={{position: 'absolute', inset: 0}}>
				<defs>
					<mask id={`hole-${a.id}`}>
						<rect width={W} height={H} fill="white" />
						<circle cx={sx} cy={sy} r={r * 1.15} fill="black" />
					</mask>
				</defs>
				<rect width={W} height={H} fill="#000" opacity={0.5 * push} mask={`url(#hole-${a.id})`} />
				{a.shape === 'circle' ? (
					<g fill="none" strokeDasharray={circ} strokeDashoffset={circ * (1 - draw)} transform={`rotate(-90 ${sx} ${sy})`}>
						<circle cx={sx} cy={sy} r={r} stroke="#000" strokeOpacity={0.6} strokeWidth={9} />
						<circle cx={sx} cy={sy} r={r} stroke={T.color.accent} strokeWidth={4} />
					</g>
				) : null}
				{a.shape === 'box' ? (
					<g fill="none" opacity={draw}>
						<rect x={sx - r} y={sy - r * 0.7} width={2 * r} height={1.4 * r} stroke="#000" strokeOpacity={0.6} strokeWidth={9} />
						<rect x={sx - r} y={sy - r * 0.7} width={2 * r} height={1.4 * r} stroke={T.color.accent} strokeWidth={4} />
					</g>
				) : null}
				{a.shape === 'arrow'
					? (() => {
							const x0 = lx;
							const x1 = labelLeft ? sx + r * 0.9 : sx - r * 0.9;
							const xe = x0 + (x1 - x0) * draw;
							const dir = labelLeft ? 1 : -1;
							return (
								<g strokeLinecap="round" opacity={draw > 0 ? 1 : 0}>
									{['#000', T.color.accent].map((c, i) => (
										<g key={c} stroke={c} strokeWidth={i ? 4 : 9} strokeOpacity={i ? 1 : 0.6} fill="none">
											<line x1={x0} y1={sy} x2={xe} y2={sy} />
											{draw > 0.95 ? <path d={`M${x1 + dir * 18} ${sy - 14} L${x1} ${sy} L${x1 + dir * 18} ${sy + 14}`} /> : null}
										</g>
									))}
								</g>
							);
						})()
					: null}
			</svg>
			{/* label beside the detail */}
			<div
				style={{
					position: 'absolute',
					top: sy,
					...(labelLeft ? {left: lx} : {right: W - lx}),
					transform: `translateY(-50%) translateX(${(1 - draw) * (labelLeft ? -10 : 10)}px)`,
					opacity: draw,
					maxWidth: 560,
					background: T.color.surface,
					[labelLeft ? 'borderLeft' : 'borderRight']: `${T.ruleWidth}px solid ${T.color.accent}`,
					borderRadius: T.radius,
					padding: '12px 18px',
					textAlign: labelLeft ? 'left' : 'right',
				}}
			>
				<div style={{fontFamily: T.font.display, fontWeight: 600, fontSize: typeSize(1), color: T.color.ink}}>{a.label}</div>
				{a.detail ? <div style={{fontFamily: T.font.body, fontSize: typeSize(-1), color: T.color.inkMuted, marginTop: 4}}>{a.detail}</div> : null}
			</div>
			{/* freeze tag */}
			{since >= 0 ? (
				<div style={{position: 'absolute', left: safe.left, top: safe.top, opacity: tagIn * out, display: 'flex', alignItems: 'center', gap: 10, background: T.color.surface, padding: '7px 12px', borderRadius: T.radius}}>
					<svg width={14} height={14} viewBox="0 0 10 10">
						<rect x="1.5" y="1" width="2.4" height="8" fill={T.color.ink} />
						<rect x="6.1" y="1" width="2.4" height="8" fill={T.color.ink} />
					</svg>
					<span style={{...capsStyle(-3), color: T.color.ink}}>{p.freezeTag}</span>
				</div>
			) : null}
		</AbsoluteFill>
	);
};
