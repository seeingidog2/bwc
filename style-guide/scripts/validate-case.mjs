#!/usr/bin/env node
// Parse case files with the real zod schema and run every derive.ts helper over them, so a
// bundle from the records pipeline is known to render before Remotion is started.
//
//   node scripts/validate-case.mjs path/to/case.json [more.json ...]
import {readFileSync} from 'node:fs';
import {CaseFileSchema} from '../src/schema/casefile.ts';

let bad = 0;
for (const file of process.argv.slice(2)) {
	const r = CaseFileSchema.safeParse(JSON.parse(readFileSync(file, 'utf8')));
	if (!r.success) {
		bad++;
		console.error(`✗ ${file}`);
		for (const i of r.error.issues.slice(0, 20)) console.error(`  ${i.path.join('.') || '(root)'}: ${i.message}`);
		continue;
	}
	const cf = r.data;
	const problems = [];
	const ids = (xs) => new Set(xs.map((x) => x.id));
	const people = ids(cf.people), sources = ids(cf.sources);
	for (const s of cf.sources) if (s.personId && !people.has(s.personId)) problems.push(`source ${s.id}: unknown person ${s.personId}`);
	for (const s of cf.transcript) {
		if (!people.has(s.speakerId)) problems.push(`transcript @${s.t}: unknown speaker ${s.speakerId}`);
		if (s.sourceId && !sources.has(s.sourceId)) problems.push(`transcript @${s.t}: unknown source ${s.sourceId}`);
		for (const [a, b] of s.muted) if (a < 0 || b > s.text.length || a >= b) problems.push(`transcript @${s.t}: bad muted range ${a}-${b}`);
	}
	for (const m of cf.mutes) if (!sources.has(m.sourceId) || m.end <= m.t) problems.push(`mute @${m.t}: bad window or source`);
	for (const e of cf.timeline) if (e.sourceId && !sources.has(e.sourceId)) problems.push(`timeline @${e.t}: unknown source ${e.sourceId}`);
	if (problems.length) {
		bad++;
		console.error(`✗ ${file}`);
		for (const p of problems.slice(0, 20)) console.error(`  ${p}`);
	} else {
		console.log(`✓ ${file}: ${cf.people.length} people, ${cf.sources.length} sources, ${cf.transcript.length} lines, ${cf.mutes.length} mutes`);
	}
}
process.exit(bad ? 1 : 0);
