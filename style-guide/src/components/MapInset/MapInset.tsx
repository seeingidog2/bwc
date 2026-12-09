import React, {useMemo} from 'react';
import {interpolate, useCurrentFrame, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {RouteTrackSchema} from '../../schema/casefile';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {ease, formatLocal, useEnvelope, useIncidentTime} from '../../lib/motion';
import {Basemap, BasemapSchema, mercatorScale, project} from './basemap';
import {distToSeg, smoothHeading, fitCamera, followCamera, projectTrack, ProjectedTrack, trackAt, trackLengthMiles, trailUntil, XY} from './geometry';

export const mapInsetSchema = z.object({
	variant: z.enum(['corner', 'half', 'full']).describe('corner = PiP mini; half = right-half panel; full = establishing shot'),
	corner: z.enum(['tr', 'tl', 'br', 'bl']).default('tr'),
	title: z.string().default('Pursuit'),
	tracks: z.array(RouteTrackSchema).min(1),
	/** Track the camera follows (corner/half). Defaults to the first `suspect` track. */
	focusTrackId: z.string().optional(),
	basemap: BasemapSchema,
	/** Incident-clock seconds at frame 0, and incident seconds per video second */
	tStart: z.number(),
	rate: z.number().positive().default(1),
	clock: z.object({t0: z.string(), timezone: z.string()}).optional(),
	/** Labeled pins (full variant). A pin with `t` appears when the incident clock reaches it. */
	pins: z.array(z.object({lat: z.number(), lng: z.number(), label: z.string(), t: z.number().optional()})).default([]),
	/** Minimum visible span in ground meters (corner/half auto-zoom floor) */
	minSpanMeters: z.number().default(650),
	markerLabels: z.boolean().default(true),
});
export type MapInsetProps = z.infer<typeof mapInsetSchema>;

type Viewport = {x: number; y: number; w: number; h: number};

const layoutFor = (props: MapInsetProps, width: number, height: number): Viewport => {
	const safe = safeArea(width, height);
	if (props.variant === 'full') return {x: 0, y: 0, w: width, h: height};
	if (props.variant === 'half') return {x: Math.round(width / 2), y: 0, w: Math.round(width / 2), h: height};
	const portrait = height > width;
	const w = portrait ? width - safe.left - safe.right : Math.round(width * 0.29);
	const h = Math.round(w * (portrait ? 0.62 : 0.66));
	// Top corners sit at title-safe and may cover the device burn-in (OBSERVATIONS 2026-12-07)
	const top = safe.top;
	const x = props.corner.endsWith('r') ? width - safe.right - w : safe.left;
	const y = props.corner.startsWith('t') ? top : height - safe.bottom - h - 96; // keep clear of the chapter bar
	return {x, y, w, h};
};

/** Per-variant stroke/label sizes in px */
const SIZES = {
	corner: {major: 6, minor: 3, service: 2.5, label: 15, trail: 4.5, unitTrail: 2.5, marker: 11, tag: 13, header: 40},
	half: {major: 8, minor: 4, service: 3, label: 19, trail: 6, unitTrail: 3, marker: 14, tag: 16, header: 56},
	full: {major: 9, minor: 4, service: 3, label: 21, trail: 6.5, unitTrail: 3, marker: 16, tag: 18, header: 0},
};

export const MapInset: React.FC<MapInsetProps> = (props) => {
	const {width, height, durationInFrames, fps} = useVideoConfig();
	const frame = useCurrentFrame();
	const vp = layoutFor(props, width, height);
	const sz = SIZES[props.variant];
	const env = useEnvelope(0, props.variant === 'full' ? 15 : T.motion.inFrames + 3, props.variant === 'full' ? 15 : T.motion.outFrames + 3);
	const t = useIncidentTime(props.tStart, props.rate);

	const tracks = useMemo(() => props.tracks.map(projectTrack), [props.tracks]);
	const focus = tracks.find((x) => x.id === props.focusTrackId) ?? tracks.find((x) => x.kind === 'suspect') ?? tracks[0];
	const others = tracks.filter((x) => x !== focus);
	const roads = useMemo(() => prepareBasemap(props.basemap), [props.basemap]);
	const refLat = props.tracks[0].points[0].lat;

	// Map area inside the panel (below the header strip)
	const mapVp: Viewport = {x: 0, y: sz.header, w: vp.w, h: vp.h - sz.header};

	// ---- camera ----
	let center: XY;
	let scale: number; // px per projected meter
	if (props.variant === 'full') {
		const fit = fitCamera(tracks, 1.35);
		const s = Math.min(mapVp.w / fit.spanX, (mapVp.h - 160) / fit.spanY);
		// slow establishing push-in over the whole shot
		const push = interpolate(frame, [0, durationInFrames], [0.92, 1.04], {extrapolateRight: 'clamp'});
		center = [fit.center[0], fit.center[1] + 40 / s]; // nudge up to leave room for the title block
		scale = s * push;
	} else {
		const cam = followCamera(focus, others, t, {minSpan: props.minSpanMeters * mercatorScale(refLat)});
		center = cam.center;
		scale = Math.min(mapVp.w, mapVp.h) / cam.span;
		// subtle settle-in on entry
		scale *= interpolate(env, [0, 1], [1.06, 1]);
	}
	const toScreen = (p: XY): XY => [(p[0] - center[0]) * scale + mapVp.w / 2, (p[1] - center[1]) * scale + mapVp.h / 2 + mapVp.y];

	// ---- roads ----
	const inView = (bb: [number, number, number, number]) => {
		const [ax, ay] = toScreen([bb[0], bb[1]]);
		const [bx, by] = toScreen([bb[2], bb[3]]);
		return !(bx < -50 || ax > mapVp.w + 50 || by < mapVp.y - 50 || ay > mapVp.y + mapVp.h + 50);
	};
	const pathOf = (pts: XY[]) => pts.map((p, i) => `${i ? 'L' : 'M'}${toScreen(p)[0].toFixed(1)} ${toScreen(p)[1].toFixed(1)}`).join('');

	const visibleRoads = roads.roads.filter((r) => inView(r.bb));
	const ordered = [...visibleRoads].sort((a, b) => CLASS_ORDER[a.cls] - CLASS_ORDER[b.cls]);

	// ---- trails & markers ----
	const focusTrail = trailUntil(focus, t);
	const routeRoadNames = useMemo(() => roadsAlong(roads.roads, focus), [roads, focus]);

	// ---- obstacles road labels must avoid: markers, their tags, visible pins ----
	const obstacles: {x: number; y: number; r: number}[] = [];
	const markers = tracks.map((tr) => ({tr, at: trackAt(tr, t)})).filter((m) => m.at);
	for (const {tr, at} of markers) {
		const [mx, my] = toScreen(at!.xy);
		obstacles.push({x: mx, y: my, r: sz.marker * 2.2});
		const tagW = tr.label.length * sz.tag * 0.62;
		const ty = tr.kind === 'suspect' ? my - sz.marker * 1.3 : my + sz.marker * 1.5;
		obstacles.push({x: mx + sz.marker + tagW / 2, y: ty, r: tagW / 2 + 6});
	}
	const pinVis = (pin: MapInsetProps['pins'][number]) => (pin.t === undefined ? 1 : interpolate(t, [pin.t, pin.t + 1.5 * props.rate], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'}));
	const pins = props.variant === 'full' ? props.pins.map((pin) => ({pin, xy: toScreen(project(pin.lng, pin.lat)), vis: pinVis(pin)})) : [];
	for (const {pin, xy, vis} of pins) {
		if (vis <= 0) continue;
		const w = pin.label.length * sz.tag * 0.66;
		obstacles.push({x: xy[0], y: xy[1], r: 12}, {x: xy[0] + 8 + w / 2, y: xy[1] - 44, r: w / 2 + 8});
	}
	const hitsObstacle = (x: number, y: number, hw: number, hh: number) =>
		obstacles.some((o) => Math.abs(o.x - x) < hw + o.r && Math.abs(o.y - y) < hh + o.r * 0.5 && Math.hypot(o.x - x, o.y - y) < Math.hypot(hw, hh) + o.r);

	// ---- road labels: world-anchored candidates (stable, slide with the map) ----
	const placed: {x: number; y: number; hw: number; hh: number}[] = [];
	const labelPos = new Map<string, [number, number][]>();
	const labels: React.ReactNode[] = [];
	const cx = mapVp.w / 2;
	const cy = mapVp.y + mapVp.h / 2;
	const labelRoads = visibleRoads
		.filter((r) => r.name && (r.cls === 'major' || routeRoadNames.has(r.name)))
		.sort((a, b) => Number(routeRoadNames.has(b.name!)) - Number(routeRoadNames.has(a.name!)) || CLASS_ORDER[b.cls] - CLASS_ORDER[a.cls]);
	for (const r of labelRoads) {
		const text = abbreviateStreet(r.ref ?? r.name!).toUpperCase();
		// one label per street name (OSM splits streets into several ways); repeat only far apart on big maps
		const minRepeat = props.variant === 'corner' ? Infinity : vp.w * 0.45;
		if (props.variant === 'corner' && labelPos.has(text)) continue;
		const textW = text.length * sz.label * 0.6;
		const textH = sz.label;
		const onRoute = routeRoadNames.has(r.name!);
		// prefer anchors near the middle of the map
		// Full (near-static camera): prefer anchors near the middle. Moving cameras: keep world order,
		// so a label stays on the same anchor until it leaves the view instead of hopping around.
		const cands = r.anchors.map((c) => ({c, s: toScreen(c.xy)}));
		if (props.variant === 'full') cands.sort((a, b) => Math.hypot(a.s[0] - cx, a.s[1] - cy) - Math.hypot(b.s[0] - cx, b.s[1] - cy));
		for (const {c, s: sxy} of cands) {
			if (c.segLen * scale < textW + 24) continue;
			let [x, y] = sxy;
			let ang = (c.angle * 180) / Math.PI;
			if (ang > 90) ang -= 180;
			if (ang < -90) ang += 180;
			const a = (ang * Math.PI) / 180;
			if (onRoute) {
				// shift along the text's "up" vector so the trail doesn't strike through it
				const off = sz.trail / 2 + sz.label * 0.75;
				x += Math.sin(a) * off;
				y += -Math.cos(a) * off;
			}
			// rotation-aware half extents
			const hw = (Math.abs(Math.cos(a)) * textW + Math.abs(Math.sin(a)) * textH) / 2;
			const hh = (Math.abs(Math.sin(a)) * textW + Math.abs(Math.cos(a)) * textH) / 2;
			if (x - hw < 8 || x + hw > mapVp.w - 8 || y - hh < mapVp.y + 8 || y + hh > mapVp.y + mapVp.h - 30) continue;
			if (placed.some((p) => Math.abs(p.x - x) < p.hw + hw + 10 && Math.abs(p.y - y) < p.hh + hh + 6)) continue;
			if (hitsObstacle(x, y, hw, hh)) continue;
			if ((labelPos.get(text) ?? []).some(([px, py]) => Math.hypot(px - x, py - y) < minRepeat)) continue;
			labelPos.set(text, [...(labelPos.get(text) ?? []), [x, y]]);
			placed.push({x, y, hw, hh});
			const edgeFade = Math.min(1, (x - hw) / 40, (mapVp.w - x - hw) / 40, (y - hh - mapVp.y) / 30, (mapVp.y + mapVp.h - y - hh) / 40);
			labels.push(
				<text
					key={`${r.id}-${c.i}`}
					x={x}
					y={y}
					transform={`rotate(${ang.toFixed(2)} ${x.toFixed(1)} ${y.toFixed(1)})`}
					dy="0.35em"
					textAnchor="middle"
					opacity={Math.max(0, edgeFade)}
					style={{
						fontFamily: T.font.display,
						fontSize: sz.label,
						fontWeight: onRoute ? 600 : 500,
						letterSpacing: '0.06em',
						fill: onRoute ? T.color.ink : T.color.map.label,
						paintOrder: 'stroke',
						stroke: T.color.map.labelHalo,
						strokeWidth: 4,
						strokeLinejoin: 'round',
					}}
				>
					{text}
				</text>,
			);
			break; // one label per road keeps the map calm
		}
	}

	// ---- scale bar (ground units) ----
	const groundPerPx = 1 / scale / mercatorScale(refLat);
	const scaleBar = niceScale(groundPerPx * (props.variant === 'corner' ? 90 : 160));

	const panelStyle: React.CSSProperties =
		props.variant === 'corner'
			? {
					left: vp.x,
					top: vp.y,
					borderRadius: T.radius,
					borderLeft: `${T.ruleWidth}px solid ${T.color.accent}`,
					boxShadow: '0 10px 40px rgba(0,0,0,0.55), 0 0 0 1px rgba(236,234,227,0.14)',
					opacity: env,
					transform: `translateY(${(1 - env) * -10}px)`,
				}
			: props.variant === 'half'
				? {left: vp.x, top: vp.y, borderLeft: `1px solid ${T.color.hairline}`, opacity: 1, clipPath: `inset(0 0 0 ${(1 - env) * 100}%)`}
				: {left: 0, top: 0, opacity: env};

	const clockText = props.clock ? formatLocal(props.clock.t0, t, props.clock.timezone, {hour: 'numeric', minute: '2-digit', second: '2-digit'}) : null;

	return (
		<div style={{position: 'absolute', width: vp.w, height: vp.h, overflow: 'hidden', background: T.color.map.land, ...panelStyle}}>
			<svg width={vp.w} height={vp.h} style={{position: 'absolute', inset: 0}}>
				{/* no clipPath (ids collide with several insets on screen); the panel's overflow:hidden + header cover it */}
				<g>
					{roads.water.map((w) => (
						<path key={w.id} d={pathOf(w.ring) + 'Z'} fill={T.color.map.water} />
					))}
					{/* casings, then fills, so intersections merge cleanly */}
					{ordered.map((r) => (
						<path key={`c${r.id}`} d={pathOf(r.xy)} fill="none" stroke={T.color.map.roadCasing} strokeWidth={sz[r.cls] + 2} strokeLinecap="round" strokeLinejoin="round" />
					))}
					{ordered.map((r) => (
						<path
							key={`f${r.id}`}
							d={pathOf(r.xy)}
							fill="none"
							stroke={r.cls === 'major' ? T.color.map.roadMajor : T.color.map.road}
							strokeWidth={sz[r.cls]}
							strokeLinecap="round"
							strokeLinejoin="round"
						/>
					))}
					{/* future route: establishing shot only, very faint so the draw-on reads */}
					{props.variant === 'full' ? <path d={pathOf(focus.xy)} fill="none" stroke={T.color.accent} strokeOpacity={0.18} strokeWidth={sz.trail} strokeDasharray="2 10" strokeLinecap="round" /> : null}
					{/* unit trails (dashed, pale blue) */}
					{others.map((o) => {
						const tr = trailUntil(o, t);
						return tr.length > 1 ? (
							<path key={`ut${o.id}`} d={pathOf(tr)} fill="none" stroke={o.kind === 'unit' ? T.color.unit : T.color.subject} strokeWidth={sz.unitTrail} strokeDasharray="7 6" strokeLinecap="round" strokeLinejoin="round" opacity={0.85} />
						) : null;
					})}
					{/* focus trail with dark casing */}
					{focusTrail.length > 1 ? (
						<>
							<path d={pathOf(focusTrail)} fill="none" stroke="rgba(0,0,0,0.75)" strokeWidth={sz.trail + 4} strokeLinecap="round" strokeLinejoin="round" />
							<path d={pathOf(focusTrail)} fill="none" stroke={focus.kind === 'suspect' ? T.color.subject : T.color.unit} strokeWidth={sz.trail} strokeLinecap="round" strokeLinejoin="round" />
						</>
					) : null}
					{labels}
					{pins.map(({pin, xy, vis}, i) => (vis > 0 ? <Pin key={i} xy={xy} label={pin.label} size={sz.tag} progress={pin.t === undefined ? undefined : vis} delay={20 + i * 12} /> : null))}
					{tracks.map((tr) => {
						const at = trackAt(tr, t);
						if (!at) return null;
						const [x, y] = toScreen(at.xy);
						const ended = t >= tr.points[tr.points.length - 1].t;
						const showTag = props.markerLabels && !(props.variant === 'full' && ended);
						return <Marker key={tr.id} x={x} y={y} heading={smoothHeading(tr, t)} kind={tr.kind} size={sz.marker} label={showTag ? tr.label : undefined} tagSize={sz.tag} frame={frame} fps={fps} bounds={mapVp} />;
					})}
				</g>
			</svg>

			{sz.header ? (
				<div
					style={{
						position: 'absolute',
						left: 0,
						right: 0,
						top: 0,
						height: sz.header,
						display: 'flex',
						alignItems: 'center',
						justifyContent: 'space-between',
						padding: `0 ${props.variant === 'corner' ? 14 : 28}px`,
						background: T.color.surfaceStrong,
						borderBottom: `1px solid ${T.color.hairline}`,
					}}
				>
					<span style={{...capsStyle(props.variant === 'corner' ? -3 : -2), color: T.color.accent}}>{props.title}</span>
					{clockText ? <span style={{fontFamily: T.font.mono, fontSize: typeSize(props.variant === 'corner' ? -3 : -2), color: T.color.ink, fontVariantNumeric: 'tabular-nums'}}>{clockText}</span> : null}
				</div>
			) : null}

			{/* footer: scale bar + attribution */}
			<div
				style={{
					position: 'absolute',
					left: props.variant === 'full' ? safeArea(width, height).left : 0,
					right: props.variant === 'full' ? safeArea(width, height).right : 0,
					paddingLeft: props.variant === 'full' ? 0 : 12,
					paddingRight: props.variant === 'full' ? 0 : 12,
					bottom: props.variant === 'full' ? 18 : 0,
					padding: props.variant === 'full' ? 0 : '14px 0 8px',
					background: props.variant === 'full' ? 'none' : `linear-gradient(transparent, ${T.color.map.land} 60%)`,
					display: 'flex',
					justifyContent: 'space-between',
					alignItems: 'flex-end',
					fontFamily: T.font.mono,
					fontSize: props.variant === 'corner' ? 11 : 14,
					color: T.color.inkFaint,
				}}
			>
				<span style={{display: 'flex', alignItems: 'flex-end', gap: 8, color: T.color.inkMuted}}>
					<span style={{display: 'inline-block', width: scaleBar.px(groundPerPx), height: 6, borderLeft: `2px solid ${T.color.inkMuted}`, borderRight: `2px solid ${T.color.inkMuted}`, borderBottom: `2px solid ${T.color.inkMuted}`}} />
					{scaleBar.label}
				</span>
				<span>{props.basemap.attribution}</span>
			</div>

			{props.variant === 'full' ? <EstablishingTitle props={props} focus={focus} env={env} /> : null}
		</div>
	);
};

// ---------- pieces ----------

const Marker: React.FC<{x: number; y: number; heading: number; kind: 'suspect' | 'unit'; size: number; label?: string; tagSize: number; frame: number; fps: number; bounds: Viewport}> = ({
	x,
	y,
	heading,
	kind,
	size,
	label,
	tagSize,
	frame,
	fps,
	bounds,
}) => {
	const color = kind === 'suspect' ? T.color.subject : T.color.unit;
	// slow, low-contrast halo: draws the eye without strobing against footage
	const pulse = (Math.sin((frame / fps) * Math.PI * 1.2) + 1) / 2;
	const tagRight = x + size + 8 + (label?.length ?? 0) * tagSize * 0.62 < bounds.w - 8;
	return (
		<g>
			{kind === 'suspect' ? (
				<>
					<circle cx={x} cy={y} r={size * (1.8 + pulse * 0.5)} fill={color} opacity={0.14 + 0.08 * (1 - pulse)} />
					{/* diamond, pointed along heading */}
					<g transform={`translate(${x} ${y}) rotate(${(heading * 180) / Math.PI})`}>
						<path d={`M${size * 1.25} 0 L0 ${size * 0.8} L${-size} 0 L0 ${-size * 0.8} Z`} fill={color} stroke="#0b0b0b" strokeWidth={2} />
					</g>
				</>
			) : (
				<>
					<circle cx={x} cy={y} r={size * 0.8} fill="#0b0b0b" opacity={0.6} />
					<circle cx={x} cy={y} r={size * 0.72} fill="none" stroke={color} strokeWidth={3} />
					<circle cx={x} cy={y} r={size * 0.22} fill={color} />
				</>
			)}
			{label ? (
				<text
					x={tagRight ? x + size + 8 : x - size - 8}
					y={kind === 'suspect' ? y - size * 0.95 : y + size * 0.95 + tagSize * 0.8}
					textAnchor={tagRight ? 'start' : 'end'}
					style={{
						fontFamily: T.font.display,
						fontSize: tagSize,
						fontWeight: 700,
						letterSpacing: T.type.tracking.caps,
						textTransform: 'uppercase',
						fill: color,
						paintOrder: 'stroke',
						stroke: '#0b0b0b',
						strokeWidth: 4,
						strokeLinejoin: 'round',
					}}
				>
					{label}
				</text>
			) : null}
		</g>
	);
};

const Pin: React.FC<{xy: XY; label: string; size: number; delay: number; progress?: number}> = ({xy, label, size, delay, progress}) => {
	const frame = useCurrentFrame();
	const p = progress !== undefined ? ease(progress) : interpolate(frame, [delay, delay + 10], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: ease});
	const [x, y] = xy;
	return (
		<g opacity={p}>
			<line x1={x} y1={y} x2={x} y2={y - 44 * p} stroke={T.color.ink} strokeWidth={2} />
			<circle cx={x} cy={y} r={5} fill={T.color.ink} stroke="#0b0b0b" strokeWidth={2} />
			<text
				x={x + 8}
				y={y - 44 * p}
				dy="0.35em"
				style={{fontFamily: T.font.display, fontSize: size, fontWeight: 600, letterSpacing: T.type.tracking.caps, textTransform: 'uppercase', fill: T.color.ink, paintOrder: 'stroke', stroke: '#0b0b0b', strokeWidth: 5}}
			>
				{label}
			</text>
		</g>
	);
};

const EstablishingTitle: React.FC<{props: MapInsetProps; focus: ProjectedTrack; env: number}> = ({props, focus, env}) => {
	const {width, height} = useVideoConfig();
	const safe = safeArea(width, height);
	const miles = trackLengthMiles(focus);
	const secs = focus.points[focus.points.length - 1].t - focus.points[0].t;
	const dur = `${Math.floor(secs / 60)} min ${Math.round(secs % 60)} s`;
	return (
		<div
			style={{
				position: 'absolute',
				left: safe.left,
				bottom: safe.bottom + 40,
				background: T.color.surface,
				padding: '18px 26px 20px',
				borderLeft: `${T.ruleWidth}px solid ${T.color.accent}`,
				borderRadius: T.radius,
				opacity: env,
				transform: `translateX(${(1 - env) * -16}px)`,
			}}
		>
			<div style={{...capsStyle(-2), color: T.color.accent, marginBottom: 6}}>{props.title}</div>
			<div style={{fontFamily: T.font.mono, fontSize: typeSize(0), color: T.color.ink, fontVariantNumeric: 'tabular-nums'}}>
				{miles.toFixed(1)} mi · {dur}
			</div>
		</div>
	);
};

// ---------- basemap prep ----------

const ABBR: [RegExp, string][] = [
	[/\bNortheast\b/gi, 'NE'], [/\bNorthwest\b/gi, 'NW'], [/\bSoutheast\b/gi, 'SE'], [/\bSouthwest\b/gi, 'SW'],
	[/^North\b/gi, 'N'], [/^South\b/gi, 'S'], [/^East\b/gi, 'E'], [/^West\b/gi, 'W'],
	[/\bAvenue\b/gi, 'Ave'], [/\bStreet\b/gi, 'St'], [/\bRoad\b/gi, 'Rd'], [/\bDrive\b/gi, 'Dr'], [/\bBoulevard\b/gi, 'Blvd'],
	[/\bCourt\b/gi, 'Ct'], [/\bLane\b/gi, 'Ln'], [/\bPlace\b/gi, 'Pl'], [/\bTerrace\b/gi, 'Ter'], [/\bHighway\b/gi, 'Hwy'],
	[/\bParkway\b/gi, 'Pkwy'], [/\bCircle\b/gi, 'Cir'], [/\bTrail\b/gi, 'Trl'], [/\bState Road\b/gi, 'SR'], [/\bCounty Road\b/gi, 'CR'],
];
/** USPS-style suffix/direction abbreviations: map labels must be short */
export const abbreviateStreet = (name: string) => ABBR.reduce((acc, [re, rep]) => acc.replace(re, rep), name);

const CLASS_ORDER = {service: 0, minor: 1, major: 2} as const;

type PreparedRoad = {
	id: number;
	cls: 'major' | 'minor' | 'service';
	name?: string;
	ref?: string;
	xy: XY[];
	bb: [number, number, number, number];
	/** label candidates at fixed world positions */
	anchors: {i: number; xy: XY; angle: number; segLen: number}[];
};

const prepareBasemap = (bm: Basemap) => {
	const roads: PreparedRoad[] = [];
	const water: {id: number; ring: XY[]}[] = [];
	bm.features.forEach((f, id) => {
		if (f.properties.kind === 'water' && f.geometry.type === 'Polygon') {
			water.push({id, ring: f.geometry.coordinates[0].map(([lng, lat]) => project(lng, lat))});
			return;
		}
		if (f.properties.kind !== 'road' || f.geometry.type !== 'LineString') return;
		const xy = f.geometry.coordinates.map(([lng, lat]) => project(lng, lat));
		const xs = xy.map((p) => p[0]);
		const ys = xy.map((p) => p[1]);
		// Label anchors every ~300 projected m of ARC LENGTH (works for OSM's many short segments).
		// Each anchor carries the local direction and the length of the straight-ish run around it.
		const cum = [0];
		for (let i = 1; i < xy.length; i++) cum.push(cum[i - 1] + Math.hypot(xy[i][0] - xy[i - 1][0], xy[i][1] - xy[i - 1][1]));
		const total = cum[cum.length - 1];
		const segAngle = (i: number) => Math.atan2(xy[i + 1][1] - xy[i][1], xy[i + 1][0] - xy[i][0]);
		const angDiff = (a: number, b: number) => Math.abs(Math.atan2(Math.sin(a - b), Math.cos(a - b)));
		const anchors: PreparedRoad['anchors'] = [];
		const nA = Math.max(1, Math.floor(total / 300));
		for (let j = 0; j < nA; j++) {
			const d = ((j + 0.5) / nA) * total;
			let i = 0;
			while (i < xy.length - 2 && cum[i + 1] < d) i++;
			const u = (d - cum[i]) / (cum[i + 1] - cum[i] || 1);
			const ang = segAngle(i);
			// walk outward while the road stays within 25° of this direction
			let lo = i;
			while (lo > 0 && angDiff(segAngle(lo - 1), ang) < 0.44) lo--;
			let hi = i;
			while (hi < xy.length - 2 && angDiff(segAngle(hi + 1), ang) < 0.44) hi++;
			const run = cum[hi + 1] - cum[lo];
			// usable length is limited by the shorter side, since the label is centered on the anchor
			const segLen = 2 * Math.min(d - cum[lo], cum[hi + 1] - d);
			anchors.push({i: j, xy: [xy[i][0] + (xy[i + 1][0] - xy[i][0]) * u, xy[i][1] + (xy[i + 1][1] - xy[i][1]) * u], angle: ang, segLen: Math.min(run, segLen)});
		}
		roads.push({id, cls: f.properties.class, name: f.properties.name, ref: f.properties.ref, xy, bb: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], anchors});
	});
	return {roads, water};
};

/** Road names the route actually runs along (vertex-to-road distance test). */
const roadsAlong = (roads: PreparedRoad[], tr: ProjectedTrack) => {
	const names = new Set<string>();
	// A road is "along" the route if 3 samples of a route segment all lie on it.
	// (A single midpoint test false-positives on cross streets at intersections.)
	const near = (p: XY, r: PreparedRoad) => {
		for (let s = 1; s < r.xy.length; s++) if (distToSeg(p, r.xy[s - 1], r.xy[s]) < 25) return true;
		return false;
	};
	for (let i = 1; i < tr.xy.length; i++) {
		const [a, b] = [tr.xy[i - 1], tr.xy[i]];
		const samples = [0.2, 0.5, 0.8].map((u) => [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u] as XY);
		for (const r of roads) if (r.name && samples.every((p) => near(p, r))) names.add(r.name);
	}
	return names;
};

const niceScale = (targetMeters: number) => {
	const feet = targetMeters * 3.28084;
	const opts: [number, string, number][] = [
		[100, '100 ft', 100 / 3.28084],
		[250, '250 ft', 250 / 3.28084],
		[500, '500 ft', 500 / 3.28084],
		[1000, '1000 ft', 1000 / 3.28084],
		[2640, '½ mi', 804.672],
		[5280, '1 mi', 1609.344],
		[10560, '2 mi', 3218.69],
	];
	const best = opts.reduce((acc, o) => (Math.abs(o[0] - feet) < Math.abs(acc[0] - feet) ? o : acc));
	return {label: best[1], px: (groundPerPx: number) => Math.round(best[2] / groundPerPx)};
};
