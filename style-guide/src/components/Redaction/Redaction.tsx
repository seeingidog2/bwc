import React from 'react';
import {AbsoluteFill, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {RedactionTrackSchema} from '../../schema/casefile';
import {capsStyle, T} from '../../theme/tokens';
import {useIncidentTime} from '../../lib/motion';
import {Footage} from '../../lib/footage';

export const redactionSchema = z.object({
	regions: z.array(RedactionTrackSchema),
	/** Default style; a region's own `style` wins */
	style: z.enum(['blur', 'pixelate', 'bar']).default('blur'),
	tStart: z.number(),
	src: z.string().optional(),
	offset: z.number().default(0),
	/** Grow each box by this fraction per side, so tracker jitter never exposes an edge */
	pad: z.number().default(0.3),
	/** Average the track over ±smooth seconds (removes tracker wobble) */
	smooth: z.number().default(0.3),
	/** Small "REDACTED" on bars wide enough to hold it */
	barLabel: z.boolean().default(true),
	/** Stand-in plate shows a person by the car (for face samples) */
	figure: z.boolean().default(true),
});
export type RedactionProps = z.infer<typeof redactionSchema>;
type Track = z.infer<typeof RedactionTrackSchema>;
type Box = {x: number; y: number; w: number; h: number};

const boxAt = (tr: Track, t: number): Box | null => {
	const b = tr.boxes;
	if (t < b[0].t - 0.05 || t > b[b.length - 1].t + 0.05) return null;
	const i = Math.max(0, b.findLastIndex((x) => x.t <= t));
	const a = b[i];
	const c = b[Math.min(i + 1, b.length - 1)];
	const f = c.t === a.t ? 0 : Math.min(1, Math.max(0, (t - a.t) / (c.t - a.t)));
	return {x: a.x + (c.x - a.x) * f, y: a.y + (c.y - a.y) * f, w: a.w + (c.w - a.w) * f, h: a.h + (c.h - a.h) * f};
};

const smoothBox = (tr: Track, t: number, win: number): Box | null => {
	if (win <= 0) return boxAt(tr, t);
	const n = 7;
	const acc = {x: 0, y: 0, w: 0, h: 0};
	let k = 0;
	for (let i = 0; i < n; i++) {
		const b = boxAt(tr, t - win + (2 * win * i) / (n - 1));
		if (!b) continue;
		acc.x += b.x;
		acc.y += b.y;
		acc.w += b.w;
		acc.h += b.h;
		k++;
	}
	return k ? {x: acc.x / k, y: acc.y / k, w: acc.w / k, h: acc.h / k} : boxAt(tr, t);
};

/** SVG pixelation filter (block px). Works on HTML content in Chrome via CSS filter:url(). */
const PixelFilter: React.FC<{id: string; block: number}> = ({id, block}) => {
	const c = Math.floor(block / 2);
	return (
		<svg width={0} height={0} style={{position: 'absolute'}}>
			<filter id={id} x="0" y="0" width="1" height="1" colorInterpolationFilters="sRGB">
				<feFlood x={c - 1} y={c - 1} width={2} height={2} />
				<feComposite width={block} height={block} />
				<feTile result="grid" />
				<feComposite in="SourceGraphic" in2="grid" operator="in" />
				<feMorphology operator="dilate" radius={c} />
			</filter>
		</svg>
	);
};

/**
 * Redacts tracked regions over the footage. Faces get an ellipse with a soft
 * edge; plates/screens/documents get a rounded rectangle. Every style is padded
 * and smoothed so it reads as deliberate: never a box that lags or slips.
 */
export const Redaction: React.FC<RedactionProps> = (p) => {
	const {width: W, height: H} = useVideoConfig();
	const t = useIncidentTime(p.tStart);
	const footage = <Footage src={p.src} tStart={p.tStart} offset={p.offset} figure={p.figure} />;
	return (
		<AbsoluteFill>
			{footage}
			{p.regions.map((r) => {
				const b = smoothBox(r, t, p.smooth);
				if (!b) return null;
				const style = r.style ?? p.style;
				const face = r.kind === 'face';
				const w = b.w * W * (1 + 2 * p.pad);
				const h = b.h * H * (1 + 2 * p.pad);
				const cx = (b.x + b.w / 2) * W;
				const cy = (b.y + b.h / 2) * H;
				const x = cx - w / 2;
				const y = cy - h / 2;
				if (style === 'bar') {
					return (
						<div key={r.id} style={{position: 'absolute', left: x, top: y, width: w, height: h, background: T.color.surfaceStrong, borderRadius: face ? '50%' : 4, display: 'flex', alignItems: 'center', justifyContent: 'center'}}>
							{p.barLabel && w > 140 && !face ? <span style={{...capsStyle(-3), fontSize: Math.min(15, h * 0.45), color: T.color.inkMuted}}>Redacted</span> : null}
						</div>
					);
				}
				const block = Math.max(10, Math.round(Math.min(w, h) / 5));
				const fid = `px-${r.id}-${block}`;
				const mask = face ? `radial-gradient(ellipse ${w / 2}px ${h / 2}px at ${cx}px ${cy}px, #000 78%, transparent 100%)` : undefined;
				return (
					<React.Fragment key={r.id}>
						{style === 'pixelate' ? <PixelFilter id={fid} block={block} /> : null}
						<AbsoluteFill
							style={{
								clipPath: face ? undefined : `inset(${y}px ${W - x - w}px ${H - y - h}px ${x}px round 4px)`,
								WebkitMaskImage: mask,
								maskImage: mask,
							}}
						>
							<AbsoluteFill style={{filter: style === 'blur' ? `blur(${Math.max(14, Math.min(w, h) * 0.22)}px) brightness(0.9)` : `url(#${fid})`}}>{footage}</AbsoluteFill>
						</AbsoluteFill>
					</React.Fragment>
				);
			})}
		</AbsoluteFill>
	);
};
