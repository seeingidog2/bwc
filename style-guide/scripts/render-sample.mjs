#!/usr/bin/env node
// Render gallery samples to /samples/<componentId>/: 1080p H.264 MP4 + PNG stills.
//
//   node scripts/render-sample.mjs                     # every sample
//   node scripts/render-sample.mjs map-inset           # all samples of a component
//   node scripts/render-sample.mjs MapInset-corner     # one sample (composition id)
//   node scripts/render-sample.mjs --stills-only ...   # skip MP4s
//   node scripts/render-sample.mjs --crf=18 ...        # higher quality (default 26)
//   node scripts/render-sample.mjs --props=path.json MapInset-corner   # merge props over the sample's defaults (pipeline use)
//
// Sample definitions (props, duration, still frames) live in src/registry.tsx.
import {bundle} from '@remotion/bundler';
import {getCompositions, renderMedia, renderStill, selectComposition} from '@remotion/renderer';
import {mkdirSync, readFileSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const stillsOnly = args.includes('--stills-only');
const propsArg = args.find((a) => a.startsWith('--props='));
const outArg = args.find((a) => a.startsWith('--out='));
// Review copies: CRF 26 is visually clean for overlays; the stand-in plate's per-frame grain is what costs bits.
const crf = Number(args.find((a) => a.startsWith('--crf='))?.slice(6) ?? 26);
const filters = args.filter((a) => !a.startsWith('--'));
const outRoot = outArg ? path.resolve(outArg.slice(6)) : path.join(root, 'samples');
const overrideProps = propsArg ? JSON.parse(readFileSync(propsArg.slice(8), 'utf8')) : null;

console.log('Bundling…');
const serveUrl = await bundle({entryPoint: path.join(root, 'src/index.ts')});

const comps = await getCompositions(serveUrl, {chromiumOptions: {gl: 'angle'}});
// Shared with src/registry.tsx: ids, component grouping, still frames
const SAMPLE_MANIFEST = Object.fromEntries(JSON.parse(readFileSync(path.join(root, 'src/samples.json'), 'utf8')).map((s) => [s.id, s]));

const selected = comps.filter((c) => {
	const m = SAMPLE_MANIFEST[c.id];
	if (!m) return false;
	return filters.length === 0 || filters.includes(c.id) || filters.includes(m.componentId);
});
if (!selected.length) {
	console.error(`No samples match ${filters.join(', ')}. Known: ${Object.keys(SAMPLE_MANIFEST).join(', ')}`);
	process.exit(1);
}

for (const listed of selected) {
	const m = SAMPLE_MANIFEST[listed.id];
	const dir = path.join(outRoot, m.componentId);
	mkdirSync(dir, {recursive: true});
	const inputProps = overrideProps ? {...listed.defaultProps, ...overrideProps} : listed.defaultProps;
	// Re-select with the final props: Remotion resolves composition.props from this, not from renderStill/renderMedia args alone
	const comp = await selectComposition({serveUrl, id: listed.id, inputProps, chromiumOptions: {gl: 'angle'}});
	for (const frame of m.stills) {
		const out = path.join(dir, `${comp.id}.f${String(frame).padStart(4, '0')}.png`);
		await renderStill({serveUrl, composition: comp, frame, output: out, inputProps, chromiumOptions: {gl: 'angle'}});
		console.log('  still', path.relative(root, out));
	}
	if (!stillsOnly) {
		const out = path.join(dir, `${comp.id}.mp4`);
		let last = -1;
		await renderMedia({
			serveUrl,
			composition: comp,
			codec: 'h264',
			crf,
			outputLocation: out,
			inputProps,
			chromiumOptions: {gl: 'angle'},
			onProgress: ({progress}) => {
				const pct = Math.floor(progress * 10) * 10;
				if (pct !== last) process.stdout.write(`\r  mp4   ${path.relative(root, out)} ${pct}%`);
				last = pct;
			},
		});
		process.stdout.write('\n');
	}
}
console.log('Done.');
