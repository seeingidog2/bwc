#!/usr/bin/env node
// Fetch a basemap (roads + water + names) for a REAL case's route bbox from
// OpenStreetMap via the Overpass API. Run once per case; output is committed
// next to the case file so renders are offline and deterministic.
//
//   node scripts/fetch-basemap.mjs <casefile.json> <out.basemap.json> [--pad=0.35] [--endpoint=URL]
//
// Free, no API key. Data © OpenStreetMap contributors (ODbL): the attribution
// string is embedded and the map component always renders it.
// Be polite: one request per case, never in a render loop.
import {readFileSync, writeFileSync} from 'node:fs';

const [casePath, outPath, ...rest] = process.argv.slice(2);
if (!casePath || !outPath) {
	console.error('usage: fetch-basemap.mjs <casefile.json> <out.basemap.json> [--pad=0.35] [--endpoint=URL]');
	process.exit(2);
}
const opt = Object.fromEntries(rest.filter((a) => a.startsWith('--')).map((a) => a.slice(2).split('=')));
const pad = Number(opt.pad ?? 0.35);
const endpoint = opt.endpoint ?? 'https://overpass-api.de/api/interpreter';

const cf = JSON.parse(readFileSync(casePath, 'utf8'));
if (cf.fictional) {
	console.error('Refusing: this case file is marked fictional. Use scripts/gen-synthetic-basemap.mjs for fixtures.');
	process.exit(1);
}
const pts = cf.route.flatMap((r) => r.points);
if (!pts.length) throw new Error('case has no route points');
let [w, s, e, n] = [Math.min(...pts.map((p) => p.lng)), Math.min(...pts.map((p) => p.lat)), Math.max(...pts.map((p) => p.lng)), Math.max(...pts.map((p) => p.lat))];
// pad, and widen to roughly 16:9 so the full-screen establishing shot never runs off the data
const dx = (e - w) * pad + 0.004;
const dy = (n - s) * pad + 0.004;
[w, s, e, n] = [w - dx, s - dy, e + dx, n + dy];
const midLat = (s + n) / 2;
const widthKm = (e - w) * 111.32 * Math.cos((midLat * Math.PI) / 180);
const heightKm = (n - s) * 110.57;
if (widthKm < heightKm * 1.78) {
	const extra = (heightKm * 1.78 - widthKm) / (111.32 * Math.cos((midLat * Math.PI) / 180)) / 2;
	[w, e] = [w - extra, e + extra];
}

const bbox = `${s},${w},${n},${e}`;
const query = `[out:json][timeout:60];
(
  way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|service|motorway_link|trunk_link|primary_link|secondary_link)$"](${bbox});
  way["natural"="water"](${bbox});
  way["waterway"="riverbank"](${bbox});
);
out geom;`;

console.error(`Overpass: bbox ${bbox} (${widthKm.toFixed(1)}×${heightKm.toFixed(1)} km)`);
// Public Overpass servers shed load with 429/502/503/504: back off exponentially, as they ask.
let res;
for (let attempt = 0, wait = 5; ; attempt++, wait *= 2) {
	res = await fetch(endpoint, {
		method: 'POST',
		headers: {'content-type': 'application/x-www-form-urlencoded', 'user-agent': 'bwc-overlays-basemap/0.1'},
		body: new URLSearchParams({data: query}),
	});
	if (res.ok || ![429, 502, 503, 504].includes(res.status) || attempt >= 4) break;
	console.error(`Overpass busy (HTTP ${res.status}); retrying in ${wait}s…`);
	await new Promise((r) => setTimeout(r, wait * 1000));
}
if (!res.ok) throw new Error(`Overpass HTTP ${res.status}: ${(await res.text()).slice(0, 300)}`);
const osm = await res.json();

const classOf = (hw) => {
	if (/^(motorway|trunk|primary|secondary)/.test(hw)) return 'major';
	if (/^(tertiary|unclassified|residential|living_street)$/.test(hw)) return 'minor';
	return 'service';
};
const r5 = (v) => Math.round(v * 1e5) / 1e5;
const features = [];
// Parking aisles, driveways and drive-throughs are noise at overlay scale
const SKIP_SERVICE = new Set(['parking_aisle', 'driveway', 'drive-through', 'alley', 'emergency_access']);
const roadWays = [];
for (const el of osm.elements ?? []) {
	if (el.type !== 'way' || !el.geometry) continue;
	const coords = el.geometry.map((g) => [r5(g.lon), r5(g.lat)]);
	const t = el.tags ?? {};
	if (t.highway) {
		if (t.highway === 'service' && t.service && SKIP_SERVICE.has(t.service)) continue;
		roadWays.push({cls: classOf(t.highway), name: t.name, ref: t.ref?.split(';')[0], coords});
	} else if (coords.length > 3) {
		const ring = coords[0][0] === coords.at(-1)[0] && coords[0][1] === coords.at(-1)[1] ? coords : [...coords, coords[0]];
		features.push({type: 'Feature', properties: {kind: 'water', ...(t.name ? {name: t.name} : {})}, geometry: {type: 'Polygon', coordinates: [ring]}});
	}
}
// Stitch ways that share a name/class and an endpoint into longer polylines (better label placement, fewer paths)
const key = (p) => `${p[0]},${p[1]}`;
const groups = new Map();
for (const w of roadWays) {
	const k = `${w.cls}|${w.name ?? ''}|${w.ref ?? ''}`;
	if (!w.name && !w.ref) {
		features.push({type: 'Feature', properties: {kind: 'road', class: w.cls}, geometry: {type: 'LineString', coordinates: w.coords}});
		continue;
	}
	(groups.get(k) ?? groups.set(k, []).get(k)).push(w.coords.slice());
}
for (const [k, lines] of groups) {
	const [cls, name, ref] = k.split('|');
	let merged = true;
	while (merged) {
		merged = false;
		outer: for (let i = 0; i < lines.length; i++)
			for (let j = 0; j < lines.length; j++) {
				if (i === j) continue;
				const a = lines[i], b = lines[j];
				if (key(a.at(-1)) === key(b[0])) lines[i] = a.concat(b.slice(1));
				else if (key(a.at(-1)) === key(b.at(-1))) lines[i] = a.concat(b.slice(0, -1).reverse());
				else if (key(a[0]) === key(b.at(-1))) lines[i] = b.concat(a.slice(1));
				else continue;
				lines.splice(j, 1);
				merged = true;
				break outer;
			}
	}
	for (const coords of lines)
		features.push({type: 'Feature', properties: {kind: 'road', class: cls, ...(name ? {name} : {}), ...(ref ? {ref} : {})}, geometry: {type: 'LineString', coordinates: coords}});
}
// water first so roads draw over it
features.sort((a, b) => (a.properties.kind === 'water' ? -1 : 0) - (b.properties.kind === 'water' ? -1 : 0));
writeFileSync(outPath, JSON.stringify({type: 'FeatureCollection', attribution: '© OpenStreetMap contributors', bbox: [w, s, e, n].map(r5), features}));
console.error(`wrote ${outPath}: ${features.length} features`);
