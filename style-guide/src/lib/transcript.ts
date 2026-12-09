/** Split text into plain and muted runs (muted = [start, end) char ranges from the case file). */
export type Run = {text: string; muted: boolean};

export const splitMuted = (text: string, muted: [number, number][] = []): Run[] => {
	const ranges = [...muted].sort((a, b) => a[0] - b[0]);
	const runs: Run[] = [];
	let i = 0;
	for (const [a, b] of ranges) {
		if (a > i) runs.push({text: text.slice(i, a), muted: false});
		runs.push({text: text.slice(Math.max(a, i), b), muted: true});
		i = Math.max(i, b);
	}
	if (i < text.length) runs.push({text: text.slice(i), muted: false});
	return runs.filter((r) => r.text.length);
};

/**
 * Progressive reveal for live captions: how many characters of `text` are
 * visible at progress p (0..1). Reveals whole words, evenly paced by length.
 */
export const revealChars = (text: string, p: number) => {
	if (p >= 1) return text.length;
	const target = text.length * Math.max(0, p);
	const next = text.indexOf(' ', Math.floor(target));
	return next === -1 ? text.length : next;
};

/**
 * Incident-clock windows where audio is muted, estimated from character
 * positions within each segment (uniform speaking rate). When the records
 * pipeline has word timings, pass exact windows instead.
 */
export const muteWindows = (segs: {t: number; end: number; text: string; muted?: [number, number][]}[]) =>
	segs.flatMap((s) =>
		(s.muted ?? []).map(([a, b]) => {
			const k = (s.end - s.t) / Math.max(1, s.text.length);
			return {t: s.t + a * k, end: s.t + b * k};
		}),
	);
