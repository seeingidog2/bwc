#!/usr/bin/env node
// Fixture-only: writes redaction tracks (and a callout) that follow the stand-in
// plate's handheld drift, as a face/plate tracker would. Mirrors plateDrift /
// plateToScreen in src/plates/BodycamPlate.tsx (keep in sync). Adds deterministic
// "tracker noise" so the samples show how each style copes with jitter.
//   node scripts/gen-fixture-tracks.mjs fixtures/case-0417-pursuit.json
import {readFileSync, writeFileSync} from 'node:fs';

const file = process.argv[2];
const cf = JSON.parse(readFileSync(file, 'utf8'));
const drift = (f, seed = 1) => ({dx: Math.sin(f / 23 + seed) * 6 + Math.sin(f / 7) * 1.5, dy: Math.cos(f / 31 + seed) * 4 + Math.sin(f / 5) * 1});
const toScreen = (x, y, f) => {
	const {dx, dy} = drift(f);
	return {x: 960 + (x - 960) * 1.04 + dx, y: 540 + (y - 540) * 1.04 + dy};
};
const r4 = (v) => Math.round(v * 1e4) / 1e4;
const noise = (i, k) => Math.sin(i * 2.7 + k) * 1.6 + Math.sin(i * 7.3 + k * 3) * 1.1; // px

// redaction samples start at incident t=225 (frame 0 of the sample)
const T0 = 225;
const track = (cx, cy, w, h, k) => {
	const boxes = [];
	for (let i = 0; i <= 120; i++) {
		const t = T0 + i / 10;
		const p = toScreen(cx, cy, (t - T0) * 30);
		const W = w * 1.04;
		const H = h * 1.04;
		boxes.push({t: r4(t), x: r4((p.x + noise(i, k) - W / 2) / 1920), y: r4((p.y + noise(i, k + 1) - H / 2) / 1080), w: r4(W / 1920), h: r4(H / 1080)});
	}
	return boxes;
};
cf.redactions = [
	{id: 'face-pass', sourceId: 'bwc-a', kind: 'face', boxes: track(1392, 548, 60, 80, 1)},
	{id: 'tag-sedan', sourceId: 'bwc-a', kind: 'plate', boxes: track(960, 769, 110, 38, 5)},
];

// callout: right brake light on the frame frozen at incident t=297 (sample frame 15 → t0 = 296.5)
const f = 15;
const bl = toScreen(1155, 750, f);
cf.annotations = [
	{id: 'brake-lights', t: 297, sourceId: 'bwc-a', x: r4(bl.x / 1920), y: r4(bl.y / 1080), r: 0.04, shape: 'circle', label: 'Brake lights on', detail: 'Car still in gear as the deputy orders the driver out'},
];

// suspect speeds: no GPS for the fleeing car, only estimates from Unit 12's GPS + distance
const est = {352: 55, 382: 62, 427: 70, 452: 68, 502: 80, 532: 50};
for (const p of cf.route.find((r) => r.kind === 'suspect').points) if (est[p.t]) Object.assign(p, {speedMph: est[p.t], speedSource: 'estimated'});

writeFileSync(file, JSON.stringify(cf, null, 2) + '\n');
console.error(`wrote ${cf.redactions.length} redaction tracks, ${cf.annotations.length} annotation(s) → ${file}`);
