// Generates a FICTIONAL street network for fixture case-0417 so the fixture
// incident is never drawn on a real town's streets. Deterministic (seeded).
// Usage: node scripts/gen-synthetic-basemap.mjs > fixtures/basemaps/case-0417.basemap.json
const bbox = [-82.19, 29.022, -82.09, 29.084]; // [w, s, e, n]
let seed = 417;
const rnd = () => ((seed = (seed * 1664525 + 1013904223) % 4294967296) / 4294967296);

const road = (name, cls, coords, ref) => ({
	type: 'Feature',
	properties: {kind: 'road', class: cls, ...(name ? {name} : {}), ...(ref ? {ref} : {})},
	geometry: {type: 'LineString', coordinates: coords},
});

// Named roads the fixture route follows (lng, lat)
const named = [
	road('Bell Ave', 'major', [[-82.19, 29.0412], [-82.09, 29.0412]]),
	road('Orchard Rd', 'major', [[-82.1447, 29.022], [-82.1447, 29.084]]),
	road('State Road 40', 'major', [[-82.19, 29.0472], [-82.09, 29.0472]], 'SR 40'),
	road('Old Mill Rd', 'minor', [[-82.1327, 29.0472], [-82.1282, 29.0517], [-82.1215, 29.0584]]),
	road('County Road 225', 'major', [[-82.1282, 29.022], [-82.1282, 29.084]], 'CR 225'),
	road('Lakeview Dr', 'minor', [[-82.1282, 29.0617], [-82.1452, 29.0617]]),
	road('Cypress St', 'minor', [[-82.1342, 29.0617], [-82.1342, 29.0705]]),
	road('Pinecrest Ct', 'service', [[-82.1342, 29.0652], [-82.1392, 29.0652]]),
];

const lake = {cx: -82.1398, cy: 29.0578, rx: 0.0034, ry: 0.0022};
const inLake = (x, y) => ((x - lake.cx) / (lake.rx + 0.0006)) ** 2 + ((y - lake.cy) / (lake.ry + 0.0006)) ** 2 < 1;
const nearNamed = (v, axis) =>
	(axis === 'lat' ? [29.0412, 29.0472, 29.0617, 29.0652] : [-82.1447, -82.1282, -82.1342]).some((n) => Math.abs(n - v) < 0.0011);

const ord = (n) => `${n}${['th', 'st', 'nd', 'rd'][n % 10 > 3 || [11, 12, 13].includes(n % 100) ? 0 : n % 10]}`;
const grid = [];
const step = 0.0026;
// East-west streets
let i = 1;
for (let lat = bbox[1] + step; lat < bbox[3]; lat += step, i++) {
	if (nearNamed(lat, 'lat')) continue;
	for (let lng = bbox[0]; lng < bbox[2]; lng += step) {
		const a = [+lng.toFixed(5), +lat.toFixed(5)], b = [+(lng + step).toFixed(5), +lat.toFixed(5)];
		if (inLake(a[0], a[1]) || inLake(b[0], b[1]) || rnd() < 0.1) continue;
		grid.push(road(`NE ${ord(i)} St`, 'minor', [a, b]));
	}
}
// North-south streets
i = 1;
for (let lng = bbox[0] + step; lng < bbox[2]; lng += step, i++) {
	if (nearNamed(lng, 'lng')) continue;
	for (let lat = bbox[1]; lat < bbox[3]; lat += step) {
		const a = [+lng.toFixed(5), +lat.toFixed(5)], b = [+lng.toFixed(5), +(lat + step).toFixed(5)];
		if (inLake(a[0], a[1]) || inLake(b[0], b[1]) || rnd() < 0.16) continue;
		grid.push(road(`NE ${ord(i)} Ave`, 'minor', [a, b]));
	}
}
// Merge adjacent collinear grid segments with the same name back into polylines
const merged = new Map();
for (const f of grid) {
	const k = f.properties.name;
	const list = merged.get(k) ?? [];
	const last = list[list.length - 1];
	const [a, b] = f.geometry.coordinates;
	if (last && last.geometry.coordinates.at(-1)[0] === a[0] && last.geometry.coordinates.at(-1)[1] === a[1]) last.geometry.coordinates.push(b);
	else list.push(structuredClone(f));
	merged.set(k, list);
}

const lakeRing = Array.from({length: 49}, (_, k) => {
	const th = (k / 48) * Math.PI * 2;
	const wob = 1 + 0.08 * Math.sin(th * 3 + 1);
	return [+(lake.cx + Math.cos(th) * lake.rx * wob).toFixed(5), +(lake.cy + Math.sin(th) * lake.ry * wob).toFixed(5)];
});
lakeRing[48] = lakeRing[0];

console.log(
	JSON.stringify({
		type: 'FeatureCollection',
		attribution: 'Synthetic basemap (fictional town)',
		bbox,
		features: [
			{type: 'Feature', properties: {kind: 'water', name: 'Lake Marlow'}, geometry: {type: 'Polygon', coordinates: [lakeRing]}},
			...[...merged.values()].flat(),
			...named,
		],
	}),
);
