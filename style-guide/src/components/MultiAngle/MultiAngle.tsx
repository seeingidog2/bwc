import React from 'react';
import {AbsoluteFill, interpolate, OffthreadVideo, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {SourceKindSchema} from '../../schema/casefile';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {ease, useEnvelope} from '../../lib/motion';
import {BodycamPlate, type PlateScene} from '../../plates/BodycamPlate';

export const angleSchema = z.object({
	sourceId: z.string(),
	/** From sources[].badge, e.g. "Deputy A · BWC" */
	badge: z.string(),
	kind: SourceKindSchema,
	/** sources[].offset: incident time (s) of this source's t=0, from audio sync */
	offset: z.number().default(0),
	/** Video file (URL or path in /public). Omit to show a stand-in plate. */
	src: z.string().optional(),
});

export const multiAngleSchema = z.object({
	/**
	 * split: 2 angles side by side. pip: active angle full-frame, the other inset.
	 * grid: 3 (one large + two) or 4 (2×2). 9:16 always stacks the active angle + one other.
	 */
	layout: z.enum(['split', 'pip', 'grid']).default('split'),
	angles: z.array(angleSchema).min(2).max(4),
	/** Incident-clock second at frame 0 (all angles are synced to it via their offsets) */
	tStart: z.number(),
	/** Active-angle switches on the incident clock. Active = highlighted + its audio plays. */
	active: z.array(z.object({t: z.number(), sourceId: z.string()})).default([]),
	/** Default top-right (over the burn-in, D12); the full-frame angle's badge takes top-left */
	pipCorner: z.enum(['tl', 'tr', 'bl', 'br']).default('tr'),
});
export type MultiAngleProps = z.infer<typeof multiAngleSchema>;
type Angle = z.infer<typeof angleSchema>;
type Rect = {x: number; y: number; w: number; h: number};

const GAP = 12;
const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;

const activeAt = (p: MultiAngleProps, t: number) => {
	const sw = [...p.active].sort((a, b) => a.t - b.t);
	let id = sw[0]?.sourceId ?? p.angles[0].sourceId;
	let since = -Infinity;
	for (const s of sw)
		if (s.t <= t) {
			id = s.sourceId;
			since = s.t;
		}
	return {id, since};
};

/** Tile rects keyed by sourceId; the first entry is drawn first (underneath). */
const layoutFor = (p: MultiAngleProps, activeId: string, W: number, H: number): [string, Rect][] => {
	const safe = safeArea(W, H);
	const ids = p.angles.map((a) => a.sourceId);
	if (H > W) {
		// 9:16: two stacked tiles: the active angle + the first other, kept in list order so tiles don't swap
		const other = ids.find((i) => i !== activeId)!;
		const shown = ids.filter((i) => i === activeId || i === other);
		const w = W;
		const h = Math.round((w * 9) / 16);
		const top = safe.top + Math.round((H - safe.top - safe.bottom - (2 * h + GAP)) / 2);
		return shown.map((id, k) => [id, {x: 0, y: top + k * (h + GAP), w, h}]);
	}
	if (p.layout === 'split') {
		const w = (W - GAP) / 2;
		const h = (w * 9) / 16;
		const y = (H - h) / 2 - 40; // a little high: leaves the lower band for captions
		return ids.slice(0, 2).map((id, i) => [id, {x: i * (w + GAP), y, w, h}]);
	}
	if (p.layout === 'pip') {
		const other = ids.find((i) => i !== activeId)!;
		const w = Math.round(W * 0.28);
		const h = Math.round((w * 9) / 16);
		const x = p.pipCorner.endsWith('l') ? safe.left : W - safe.right - w;
		const y = p.pipCorner.startsWith('t') ? safe.top : H - safe.bottom - h - 220;
		return [
			[activeId, {x: 0, y: 0, w: W, h: H}],
			[other, {x, y, w, h}],
		];
	}
	if (ids.length === 4) {
		const w = (W - GAP) / 2;
		const h = (H - GAP) / 2;
		return ids.map((id, i) => [id, {x: (i % 2) * (w + GAP), y: Math.floor(i / 2) * (h + GAP), w, h}]);
	}
	// grid of 3: one large + two stacked; the large slot is fixed (first angle) so tiles never jump
	const big = (W - GAP + (16 * GAP) / 18) / 1.5; // big + GAP + small = W
	const bigH = (big * 9) / 16;
	const sh = (bigH - GAP) / 2;
	const sw = (sh * 16) / 9;
	const x0 = (W - (big + GAP + sw)) / 2;
	const y0 = (H - bigH) / 2;
	return [
		[ids[0], {x: x0, y: y0, w: big, h: bigH}],
		[ids[1], {x: x0 + big + GAP, y: y0, w: sw, h: sh}],
		[ids[2], {x: x0 + big + GAP, y: y0 + sh + GAP, w: sw, h: sh}],
	];
};

const sceneFor = (a: Angle, i: number, all: Angle[]): PlateScene => {
	if (a.kind === 'dashcam') return 'dashcam';
	const firstBwc = all.find((x) => x.kind === 'bwc');
	return firstBwc && firstBwc.sourceId === a.sourceId ? 'bwc' : 'bwc-alt';
};

const Footage: React.FC<{angle: Angle; index: number; all: Angle[]; rect: Rect; tStart: number; volume: (f: number) => number}> = ({angle, index, all, rect, tStart, volume}) => {
	const {fps} = useVideoConfig();
	if (angle.src) {
		const src = /^(https?:|blob:|data:)/.test(angle.src) ? angle.src : staticFile(angle.src);
		// source-local time = incident time - offset
		return <OffthreadVideo src={src} trimBefore={Math.max(0, Math.round((tStart - angle.offset) * fps))} volume={volume} style={{width: '100%', height: '100%', objectFit: 'cover'}} />;
	}
	// Stand-in: render the 1080p plate and scale it, so burn-in/grain stay proportional
	const k = rect.w / 1920;
	return (
		<div style={{width: 1920, height: 1080, transform: `scale(${k}, ${rect.h / 1080})`, transformOrigin: '0 0'}}>
			<BodycamPlate scene={sceneFor(angle, index, all)} seed={index * 3 + 1} burnInText={angle.sourceId.toUpperCase()} />
		</div>
	);
};

const AudioGlyph: React.FC<{size: number; color: string}> = ({size, color}) => {
	const frame = useCurrentFrame();
	return (
		<svg width={size} height={size} viewBox="0 0 12 12" style={{display: 'block'}}>
			{[0, 1, 2].map((i) => {
				const h = 3 + 7 * Math.abs(Math.sin(frame / (4 + i * 1.7) + i));
				return <rect key={i} x={1 + i * 4} y={11 - h} width={2.4} height={h} fill={color} />;
			})}
		</svg>
	);
};

/**
 * 2–4 synced angles with source badges. The active angle (whose audio you hear)
 * gets an accent outline, an inverted badge and an audio glyph; others dim a
 * little. Tiles never move when the active angle changes (except PiP, which
 * cuts like an edit), so the viewer's eye keeps its map of who is where.
 */
/** `gain` (pipeline use, not part of the schema): extra volume factor per frame, e.g. ducking under narration. */
export const MultiAngle: React.FC<MultiAngleProps & {gain?: (frame: number) => number}> = (p) => {
	const frame = useCurrentFrame();
	const {width: W, height: H, fps} = useVideoConfig();
	const safe = safeArea(W, H);
	const env = useEnvelope(0);
	const t = p.tStart + frame / fps;
	const {id: activeId, since} = activeAt(p, t);
	const rects = layoutFor(p, activeId, W, H);
	const sinceSwitch = (t - since) * fps;
	const hi = interpolate(sinceSwitch, [0, 6], [0, 1], {...clamp, easing: ease});
	const pipIn = interpolate(sinceSwitch, [0, 8], [0, 1], {...clamp, easing: ease});
	const fullFrame = (r: Rect) => r.w === W && r.h === H;
	const smallTile = (r: Rect) => r.w < W * 0.4;

	return (
		<AbsoluteFill style={{background: T.color.surfaceStrong}}>
			{rects.map(([id, r]) => {
				const i = p.angles.findIndex((a) => a.sourceId === id);
				const angle = p.angles[i];
				const isActive = id === activeId;
				const volume = (f: number) => (activeAt(p, p.tStart + f / fps).id === id ? (p.gain ? p.gain(f) : 1) : 0);
				const badgeStep = smallTile(r) ? -3 : -2;
				// badge sits inside the tile AND inside title-safe (edge-to-edge tiles push it in)
				const base = smallTile(r) ? 10 : 18;
				const inset = Math.max(base, safe.left - r.x);
				const insetTop = Math.max(base, safe.top - r.y);
				const pad = smallTile(r) ? '5px 9px' : '7px 12px';
				const isPip = p.layout === 'pip' && !fullFrame(r) && H < W;
				const multi = !fullFrame(r) || isPip;
				return (
					<div
						key={id}
						style={{
							position: 'absolute',
							left: r.x,
							top: r.y,
							width: r.w,
							height: r.h,
							overflow: 'hidden',
							opacity: isPip ? pipIn : 1,
							boxShadow: isPip ? '0 6px 24px rgba(0,0,0,0.6)' : undefined,
						}}
					>
						<div style={{width: '100%', height: '100%', filter: multi && !isActive ? 'brightness(0.72) saturate(0.8)' : undefined}}>
							<Footage angle={angle} index={i} all={p.angles} rect={r} tStart={p.tStart} volume={volume} />
						</div>
						{/* active outline */}
						{multi ? (
							<div
								style={{
									position: 'absolute',
									inset: 0,
									border: `${isActive ? 4 : 1}px solid ${isActive ? T.color.accent : T.color.hairline}`,
									opacity: isActive ? hi : 1,
								}}
							/>
						) : null}
						{/* source badge */}
						<div
							style={{
								position: 'absolute',
								left: inset,
								top: insetTop,
								display: 'flex',
								alignItems: 'center',
								gap: 8,
								padding: pad,
								borderRadius: T.radius,
								background: isActive && multi ? T.color.accent : T.color.surface,
								color: isActive && multi ? T.color.onAccent : T.color.ink,
								opacity: env,
								...capsStyle(badgeStep, 600),
								letterSpacing: '0.1em',
								whiteSpace: 'nowrap',
							}}
						>
							{angle.badge}
							{isActive && multi ? <AudioGlyph size={typeSize(badgeStep) * 0.8} color={T.color.onAccent} /> : null}
						</div>
					</div>
				);
			})}
		</AbsoluteFill>
	);
};
