#!/usr/bin/env node
// Render an Episode from a casefile export bundle (case.json + edit.json + manifest.json + media/).
// The bundle must live under public/ so Remotion can serve its media (casefile render puts it at
// public/bundles/<case>/).
//
//   node scripts/render-episode.mjs --bundle=public/bundles/<case> --out=out/<case>.mp4
//   node scripts/render-episode.mjs --bundle=... --check          # validate + plan only, no render
//   node scripts/render-episode.mjs --bundle=... --final ...      # refuse draft / unvoiced narration
//   node scripts/render-episode.mjs --bundle=... --stills=0,450   # PNG frames instead of a video
//   --crf=18 (default 20)  --frames=0-299 (partial render, for previews)
import {bundle} from '@remotion/bundler';
import {renderMedia, renderStill, selectComposition} from '@remotion/renderer';
import {mkdirSync, readFileSync, rmSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const arg = (k) => process.argv.slice(2).find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3);
const flag = (k) => process.argv.includes(`--${k}`);

const bundleDir = path.resolve(arg('bundle') ?? '');
const publicDir = path.join(root, 'public');
const rel = path.relative(publicDir, bundleDir);
if (!arg('bundle') || rel.startsWith('..') || path.isAbsolute(rel)) {
	console.error(`--bundle must be a directory under ${publicDir}`);
	process.exit(2);
}
const read = (f) => JSON.parse(readFileSync(path.join(bundleDir, f), 'utf8'));
const manifest = read('manifest.json');
const inputProps = {
	caseFile: read('case.json'),
	edit: read('edit.json'),
	media: manifest.media ?? {},
	base: rel.split(path.sep).join('/') + '/',
	final: flag('final'),
};

console.error('Bundling…');
const serveUrl = await bundle({entryPoint: path.join(root, 'src/index.ts'), publicDir});
// bundle() copies all of public/ (footage included) into a temp dir and never removes it:
// hundreds of MB per run. Remove it on every exit path.
process.on('exit', () => {
	try {
		rmSync(serveUrl, {recursive: true, force: true});
	} catch {}
});
let comp;
try {
	comp = await selectComposition({serveUrl, id: 'Episode', inputProps});
} catch (e) {
	console.error(String(e?.message ?? e));
	process.exit(1);
}
const summary = {case: inputProps.caseFile.id, frames: comp.durationInFrames, fps: comp.fps, seconds: comp.durationInFrames / comp.fps, final: inputProps.final};
if (flag('check')) {
	console.log(JSON.stringify({ok: true, ...summary}));
	process.exit(0);
}

const out = path.resolve(arg('out') ?? path.join(root, 'out', `${summary.case}.mp4`));
mkdirSync(path.dirname(out), {recursive: true});
const stills = arg('stills');
if (stills) {
	const files = [];
	for (const f of stills.split(',').map(Number)) {
		const file = out.replace(/\.mp4$/, '') + `.f${String(f).padStart(5, '0')}.png`;
		await renderStill({composition: comp, serveUrl, inputProps, frame: f, output: file});
		files.push(file);
	}
	console.log(JSON.stringify({ok: true, ...summary, stills: files}));
	process.exit(0);
}
const range = arg('frames')?.split('-').map(Number);
let last = -1;
await renderMedia({
	composition: comp,
	serveUrl,
	codec: 'h264',
	crf: Number(arg('crf') ?? 20),
	audioCodec: 'aac',
	outputLocation: out,
	inputProps,
	frameRange: range ? [range[0], range[1]] : undefined,
	chromiumOptions: {gl: 'angle'},
	onProgress: ({progress}) => {
		const pct = Math.floor(progress * 100);
		if (pct >= last + 5) {
			last = pct;
			console.error(`rendering ${pct}%`);
		}
	},
});
console.log(JSON.stringify({ok: true, ...summary, out}));
