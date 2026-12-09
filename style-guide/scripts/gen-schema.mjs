#!/usr/bin/env node
// Write fixtures/{casefile,edit}.schema.json from the zod schemas (src/schema/), the single
// source of truth for the case-file contract. The records pipeline (casefile) vendors this file
// and validates every export against it; its test fails if its copy drifts from this one.
//
//   node scripts/gen-schema.mjs           # write
//   node scripts/gen-schema.mjs --check   # exit 1 if the file is stale
import {readFileSync, writeFileSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {z} from 'zod';
import {CaseFileSchema} from '../src/schema/casefile.ts';
import {EditSchema} from '../src/schema/edit.ts';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
// io: 'input' = what a producer may write (fields with defaults are optional).
const TARGETS = [
	{schema: CaseFileSchema, file: 'fixtures/casefile.schema.json', title: 'CaseFile', src: 'src/schema/casefile.ts', what: 'Case file: the input contract between the records pipeline and the overlay components.'},
	{schema: EditSchema, file: 'fixtures/edit.schema.json', title: 'Edit', src: 'src/schema/edit.ts', what: 'Edit (cut list) for the Episode composition, from the records pipeline.'},
];
let stale = false;
for (const t of TARGETS) {
	const out = path.join(root, t.file);
	const schema = {
		...z.toJSONSchema(t.schema, {io: 'input', target: 'draft-2020-12'}),
		$id: `https://bwc.invalid/${path.basename(t.file)}`,
		title: t.title,
		description: `${t.what} Generated from ${t.src}; do not edit.`,
	};
	const text = JSON.stringify(schema, null, '\t') + '\n';
	if (process.argv.includes('--check')) {
		let cur = '';
		try {
			cur = readFileSync(out, 'utf8');
		} catch {}
		if (cur !== text) {
			console.error(`${t.file} is stale: run \`npm run schema\``);
			stale = true;
		}
	} else {
		writeFileSync(out, text);
		console.log(`wrote ${t.file}`);
	}
}
if (stale) process.exit(1);
if (process.argv.includes('--check')) console.log('schemas up to date');
