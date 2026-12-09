import type {z} from 'zod';
import type {RouteTrackSchema} from '../../schema/casefile';
import {project} from './basemap';

export type Track = z.infer<typeof RouteTrackSchema>;
export type XY = [number, number];

export type ProjectedTrack = Track & {xy: XY[]};

export const projectTrack = (tr: Track): ProjectedTrack => ({...tr, xy: tr.points.map((p) => project(p.lng, p.lat))});

/** Position + heading (radians, screen space) at incident time t. null before the track starts. */
export const trackAt = (tr: ProjectedTrack, t: number): {xy: XY; heading: number; idx: number; frac: number} | null => {
	const pts = tr.points;
	if (t < pts[0].t) return null;
	const last = pts.length - 1;
	if (t >= pts[last].t) {
		const h = Math.atan2(tr.xy[last][1] - tr.xy[last - 1][1], tr.xy[last][0] - tr.xy[last - 1][0]);
		return {xy: tr.xy[last], heading: h, idx: last - 1, frac: 1};
	}
	let i = 0;
	while (i < last - 1 && pts[i + 1].t <= t) i++;
	const f = (t - pts[i].t) / (pts[i + 1].t - pts[i].t);
	const a = tr.xy[i];
	const b = tr.xy[i + 1];
	return {xy: [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f], heading: Math.atan2(b[1] - a[1], b[0] - a[0]), idx: i, frac: f};
};

/** Polyline from track start to time t (projected). */
export const trailUntil = (tr: ProjectedTrack, t: number): XY[] => {
	const at = trackAt(tr, t);
	if (!at) return [];
	return [...tr.xy.slice(0, at.idx + 1), at.xy];
};

/** Clamp t into the track's time range (for camera sampling). */
const clampT = (tr: Track, t: number) => Math.min(Math.max(t, tr.points[0].t), tr.points[tr.points.length - 1].t);

/**
 * Deterministic "smooth follow" camera: center = mean of the focus track's
 * positions over a window around t, span = extent of that window (+ nearby
 * tracks), averaged over a few sample times so zoom never snaps.
 * Pure function of t → identical output on every render (no frame-to-frame state).
 */
export const followCamera = (
	focus: ProjectedTrack,
	others: ProjectedTrack[],
	t: number,
	{minSpan, lookBack = 14, lookAhead = 5, pad = 1.5}: {minSpan: number; lookBack?: number; lookAhead?: number; pad?: number},
) => {
	const sampleCenter = (tc: number) => {
		let sx = 0;
		let sy = 0;
		let n = 0;
		for (let dt = -6; dt <= 3; dt += 0.5) {
			const p = trackAt(focus, clampT(focus, tc + dt))!;
			sx += p.xy[0];
			sy += p.xy[1];
			n++;
		}
		return [sx / n, sy / n] as XY;
	};
	const sampleSpan = (tc: number, center: XY) => {
		let r = 0;
		for (let dt = -lookBack; dt <= lookAhead; dt += 1) {
			const p = trackAt(focus, clampT(focus, tc + dt))!;
			r = Math.max(r, Math.abs(p.xy[0] - center[0]), Math.abs(p.xy[1] - center[1]));
		}
		for (const o of others) {
			const p = trackAt(o, tc);
			if (!p) continue;
			const d = Math.max(Math.abs(p.xy[0] - center[0]), Math.abs(p.xy[1] - center[1]));
			if (d < minSpan * 1.2) r = Math.max(r, d);
		}
		return Math.max(minSpan, r * 2 * pad);
	};
	const center = sampleCenter(t);
	let span = 0;
	const offsets = [-3, -1.5, 0, 1.5, 3];
	for (const o of offsets) span += sampleSpan(t + o, sampleCenter(t + o));
	span /= offsets.length;
	return {center, span};
};

/** Camera that fits every track entirely (establishing shot). */
export const fitCamera = (tracks: ProjectedTrack[], pad = 1.25) => {
	let x0 = Infinity;
	let y0 = Infinity;
	let x1 = -Infinity;
	let y1 = -Infinity;
	for (const tr of tracks)
		for (const [x, y] of tr.xy) {
			x0 = Math.min(x0, x);
			y0 = Math.min(y0, y);
			x1 = Math.max(x1, x);
			y1 = Math.max(y1, y);
		}
	return {center: [(x0 + x1) / 2, (y0 + y1) / 2] as XY, spanX: (x1 - x0) * pad, spanY: (y1 - y0) * pad};
};

const toRad = (d: number) => (d * Math.PI) / 180;
export const haversineMeters = (a: {lat: number; lng: number}, b: {lat: number; lng: number}) => {
	const R = 6371000;
	const dLat = toRad(b.lat - a.lat);
	const dLng = toRad(b.lng - a.lng);
	const h = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLng / 2) ** 2;
	return 2 * R * Math.asin(Math.sqrt(h));
};

export const trackLengthMiles = (tr: Track) => {
	let m = 0;
	for (let i = 1; i < tr.points.length; i++) m += haversineMeters(tr.points[i - 1], tr.points[i]);
	return m / 1609.344;
};

/** Distance from point p to segment ab (same units). */
export const distToSeg = (p: XY, a: XY, b: XY) => {
	const dx = b[0] - a[0];
	const dy = b[1] - a[1];
	const l2 = dx * dx + dy * dy || 1;
	const u = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2));
	return Math.hypot(p[0] - (a[0] + u * dx), p[1] - (a[1] + u * dy));
};

/** Heading from the position 1.5 s either side of t: turns read as turns, not snaps. */
export const smoothHeading = (tr: ProjectedTrack, t: number, win = 1.5) => {
	const t0 = tr.points[0].t;
	const t1 = tr.points[tr.points.length - 1].t;
	const a = trackAt(tr, Math.max(t0, Math.min(t1, t - win)))!;
	const b = trackAt(tr, Math.max(t0, Math.min(t1, t + win)))!;
	const dx = b.xy[0] - a.xy[0];
	const dy = b.xy[1] - a.xy[1];
	return Math.hypot(dx, dy) < 1e-6 ? (trackAt(tr, t)?.heading ?? 0) : Math.atan2(dy, dx);
};
